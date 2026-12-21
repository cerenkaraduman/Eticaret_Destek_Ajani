"""Terminal arayüzü.

Kullanım:
    python cli.py                      # C-1001 müşterisi olarak başlar
    python cli.py --customer C-1002
    python cli.py --reset              # örnek veriyi sıfırlar
"""

from __future__ import annotations

import argparse
import json
import sys

from support_agent.session import Reply, SupportApp


def print_reply(reply: Reply, show_trace: bool) -> None:
    if show_trace:
        for step in reply.trace:
            if step["type"] == "call":
                print(f"  → araç: {step['tool']}({json.dumps(step['args'], ensure_ascii=False)})")
            else:
                print(f"  ← sonuç: {step['content'][:160]}")
    if reply.notice:
        print(f"\n[UYARI] {reply.notice}")
    if reply.blocked and reply.guard_code not in ("OK", "PENDING_APPROVAL"):
        print(f"\n[GUARDRAIL: {reply.guard_code}]")
    print(f"\nAsistan: {reply.text}")
    for action in reply.pending_actions:
        print(f"\n  ⚠ ONAY GEREKİYOR: {action['name']} {json.dumps(action['args'], ensure_ascii=False)}")
    if reply.latency:
        print(f"  ({reply.latency:.1f} sn)")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="TeknoMarket müşteri destek agent'ı")
    parser.add_argument("--customer", default="C-1001", help="Oturum açan müşteri (C-1001, C-1002, C-1003)")
    parser.add_argument("--reset", action="store_true", help="Örnek veriyi sıfırla")
    parser.add_argument("--no-trace", action="store_true", help="Araç adımlarını gösterme")
    args = parser.parse_args()

    app = SupportApp(reset_db=args.reset)
    session = app.new_session(args.customer)
    print(f"TeknoMarket Destek Asistanı — müşteri: {session.context.customer_name} ({args.customer})")
    print("Çıkmak için 'çıkış' yazın.\n")

    while True:
        try:
            text = input("Siz: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in {"çıkış", "cikis", "exit", "quit"}:
            break
        reply = session.ask(text)
        print_reply(reply, not args.no_trace)

        while reply.needs_approval:
            answer = input("\nOnaylıyor musunuz? (e/h): ").strip().lower()
            if answer in {"e", "evet", "y"}:
                reply = session.decide(True)
            elif answer in {"h", "hayır", "hayir", "n"}:
                reply = session.decide(False)
            else:
                continue
            print_reply(reply, not args.no_trace)


if __name__ == "__main__":
    main()
