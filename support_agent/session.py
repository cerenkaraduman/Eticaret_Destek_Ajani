"""Oturum yönetimi: guardrail -> agent -> onay (HITL) -> output guard akışı.

Her müşteri oturumu benzersiz bir thread_id ile çalışır; kısa vadeli hafıza
(konuşma geçmişi) LangGraph checkpointer'ında bu kimlikle tutulur.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from .config import Settings, settings as default_settings
from .db import open_database
from .guardrails import check_input, check_output
from .rag import build_knowledge_base
from .services import StoreService
from .tools import CustomerContext, build_tools, return_needs_approval


@dataclass
class Reply:
    text: str
    trace: list[dict] = field(default_factory=list)
    pending_actions: list[dict] = field(default_factory=list)
    blocked: bool = False
    guard_code: str = "OK"
    notice: str = ""
    error: str = ""
    latency: float = 0.0

    @property
    def tools_called(self) -> list[str]:
        return [step["tool"] for step in self.trace if step["type"] == "call"]

    @property
    def needs_approval(self) -> bool:
        return bool(self.pending_actions)


def _short(content: Any, limit: int = 600) -> str:
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " …"


class SupportApp:
    """Uygulamanın paylaşılan bileşenleri (veritabanı, servis, araçlar, agent)."""

    def __init__(self, settings: Settings = default_settings, reset_db: bool = False, model=None):
        self.settings = settings
        self.db = open_database(settings.db_path, reset=reset_db)
        self.service = StoreService(self.db)
        self.tools = build_tools(self.service, lambda: build_knowledge_base(settings))
        # Agent'ın kendisi oturumdan bağımsızdır; oturumlar thread_id ile ayrılır.
        from .agent import build_agent

        self.agent = build_agent(settings, self.tools, return_needs_approval(self.service), model=model)

    def new_session(self, customer_id: str) -> "SupportSession":
        customer = self.service.get_customer(customer_id)
        if customer is None:
            raise ValueError(f"Müşteri bulunamadı: {customer_id}")
        return SupportSession(self, CustomerContext(customer["customer_id"], customer["name"]))


class SupportSession:
    def __init__(self, app: SupportApp, context: CustomerContext):
        self.app = app
        self.context = context
        self.thread_id = str(uuid.uuid4())
        self.config = {"configurable": {"thread_id": self.thread_id}, "recursion_limit": 25}
        self.pending_actions: list[dict] = []

    # ------------------------------------------------------------------ public
    def ask(self, text: str) -> Reply:
        if self.pending_actions:
            return Reply(
                text="Önce bekleyen işlem için onay veya ret kararı vermeniz gerekiyor.",
                pending_actions=self.pending_actions,
                blocked=True,
                guard_code="PENDING_APPROVAL",
            )
        guard = check_input(text, self.app.settings.max_input_chars)
        if not guard.allowed:
            return Reply(text=guard.message, blocked=True, guard_code=guard.code)
        reply = self._run({"messages": [{"role": "user", "content": guard.text}]})
        if guard.code != "OK":
            reply.guard_code, reply.notice = guard.code, guard.message
        return reply

    def decide(self, approve: bool, note: str = "") -> Reply:
        if not self.pending_actions:
            return Reply(text="Onay bekleyen bir işlem yok.", blocked=True, guard_code="NO_PENDING")
        decision = (
            {"type": "approve"}
            if approve
            else {"type": "reject", "message": note or "Müşteri bu işlemi onaylamadı; işlemi yapma ve başka bir isteği olup olmadığını sor."}
        )
        decisions = [decision for _ in self.pending_actions]
        return self._run(Command(resume={"decisions": decisions}))

    # ------------------------------------------------------------------ internals
    def _message_count(self) -> int:
        state = self.app.agent.get_state(self.config)
        return len(state.values.get("messages", [])) if state and state.values else 0

    def _run(self, payload) -> Reply:
        started = perf_counter()
        before = self._message_count()
        try:
            self.app.agent.invoke(payload, self.config, context=self.context)
        except GraphRecursionError:
            return self._failure("Talebiniz beklenenden fazla adım gerektirdi. Lütfen daha kısa ve tek bir konu ile tekrar deneyin.", "RECURSION_LIMIT", started)
        except Exception as error:  # Model sunucusu kapalı, zaman aşımı vb.
            name = type(error).__name__
            if "connect" in str(error).lower() or "Connect" in name:
                msg = "Yapay zeka modeline şu an ulaşılamıyor (Ollama çalışıyor mu?). Lütfen biraz sonra tekrar deneyin."
            else:
                msg = "Talebiniz işlenirken beklenmeyen bir hata oluştu. Lütfen tekrar deneyin."
            return self._failure(msg, name, started)

        state = self.app.agent.get_state(self.config)
        new_messages = state.values.get("messages", [])[before:]
        trace = self._trace(new_messages)

        self.pending_actions = []
        for item in state.interrupts or ():
            value = item.value or {}
            self.pending_actions.extend(value.get("action_requests", []))

        if self.pending_actions:
            text = "Aşağıdaki işlem için onayınız gerekiyor."
        else:
            answers = [m for m in new_messages if isinstance(m, AIMessage) and not m.tool_calls and m.content]
            text = check_output(answers[-1].content) if answers else ""
            if not text:
                text = "Üzgünüm, bu talebe şu an net bir cevap üretemedim. Talebinizi biraz daha açık yazabilir misiniz?"

        return Reply(text=text, trace=trace, pending_actions=list(self.pending_actions),
                     latency=round(perf_counter() - started, 2))

    @staticmethod
    def _trace(messages) -> list[dict]:
        trace = []
        for m in messages:
            if isinstance(m, AIMessage):
                for call in m.tool_calls:
                    trace.append({"type": "call", "tool": call["name"], "args": call["args"]})
            elif isinstance(m, ToolMessage):
                trace.append({"type": "result", "tool": m.name, "content": _short(m.content)})
        return trace

    def _failure(self, message: str, error: str, started: float) -> Reply:
        self.pending_actions = []
        return Reply(text=message, error=error, latency=round(perf_counter() - started, 2))
