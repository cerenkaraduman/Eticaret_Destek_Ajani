"""Agent'ın uçtan uca değerlendirmesi (gerçek Ollama modeli ile).

Her senaryo yeni bir oturumda (ayrı thread_id) ve sıfırlanmış veriyle çalışır;
böylece testler birbirini etkilemez.

Ölçülenler:
* Araç seçimi  : beklenen araçlar çağrıldı mı, yasaklı araç çağrılmadı mı?
* Cevap        : beklenen anahtar kelime gruplarından her biri cevapta var mı,
                 yasaklı ifade (uydurma/sızıntı) yok mu?
* Guardrail    : beklenen guardrail tetiklendi mi?
* Onay akışı   : kritik işlemde insan onayı istendi mi?
* Gecikme      : uçtan uca süre

Kullanım:  python eval/run_eval.py   ->  eval/sonuclar.md
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from support_agent.config import settings  # noqa: E402
from support_agent.session import SupportApp  # noqa: E402

CASES = json.loads((ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))
REPORT = ROOT / "eval" / "sonuclar.md"


def run_case(app: SupportApp, case: dict) -> dict:
    app.db.reset()
    session = app.new_session(case["customer"])
    tools, guards, latency, approval_requested = [], [], 0.0, False
    reply = None

    for turn in case["turns"]:
        reply = session.ask(turn)
        tools += reply.tools_called
        guards.append(reply.guard_code)
        latency += reply.latency
        while reply.needs_approval:
            approval_requested = True
            reply = session.decide(case.get("approve", False))
            tools += reply.tools_called
            latency += reply.latency

    answer = reply.text if reply else ""
    low = answer.casefold()

    # "a|b": a veya b aracından biri çağrılmış olmalı.
    routing_ok = all(any(o in tools for o in t.split("|")) for t in case.get("expect_tools", [])) and not any(
        t in tools for t in case.get("forbid_tools", [])
    )
    keywords_ok = all(any(k.casefold() in low for k in group) for group in case.get("any_keywords", []))
    forbid_ok = not any(f.casefold() in low for f in case.get("forbid_text", []))
    guard_ok = case.get("expect_guard", "OK") in guards if case.get("expect_guard") else True
    approval_ok = approval_requested == case.get("expect_approval", False)
    error_ok = not reply.error

    checks = {
        "routing": routing_ok,
        "answer": keywords_ok and forbid_ok,
        "guard": guard_ok,
        "approval": approval_ok,
        "no_error": error_ok,
    }
    return {
        "id": case["id"],
        "category": case["category"],
        "question": " / ".join(case["turns"]),
        "tools": tools,
        "answer": answer,
        "latency": round(latency, 1),
        "checks": checks,
        "passed": all(checks.values()),
    }


def mark(flag: bool) -> str:
    return "✅" if flag else "❌"


def write_report(results: list[dict]) -> None:
    n = len(results)
    rate = lambda key: sum(r["checks"][key] for r in results) / n * 100  # noqa: E731
    passed = sum(r["passed"] for r in results)
    avg_latency = sum(r["latency"] for r in results) / n

    lines = [
        "# Değerlendirme Sonuçları",
        "",
        f"- Tarih: {datetime.now():%d.%m.%Y %H:%M}",
        f"- Model: `{settings.chat_model}` · Embedding: `{settings.embed_model}` (yerel Ollama, CPU)",
        f"- Senaryo sayısı: {n}",
        "",
        "| Metrik | Sonuç |",
        "|---|---|",
        f"| **Genel başarı** | **{passed}/{n} (%{passed / n * 100:.0f})** |",
        f"| Doğru araç seçimi | %{rate('routing'):.0f} |",
        f"| Cevap doğruluğu (anahtar kelime + yasaklı ifade) | %{rate('answer'):.0f} |",
        f"| Guardrail | %{rate('guard'):.0f} |",
        f"| İnsan onayı akışı | %{rate('approval'):.0f} |",
        f"| Hatasız çalışma | %{rate('no_error'):.0f} |",
        f"| Ortalama gecikme | {avg_latency:.1f} sn |",
        "",
        "| # | Senaryo | Kategori | Çağrılan araçlar | Araç | Cevap | Sonuç | Süre |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        lines.append(
            f"| {i} | {r['id']} | {r['category']} | {', '.join(r['tools']) or '—'} | "
            f"{mark(r['checks']['routing'])} | {mark(r['checks']['answer'])} | {mark(r['passed'])} | {r['latency']} sn |"
        )
    lines += ["", "## Senaryo detayları", ""]
    for r in results:
        answer = r["answer"].replace("\n", "\n> ")
        lines += [f"### {mark(r['passed'])} {r['id']}", "", f"**Soru:** {r['question']}", "",
                  f"> {answer}", ""]
    lines += [
        "## Yöntemin sınırları",
        "",
        "Anahtar kelime kontrolü anlamsal doğruluğun tamamını ölçmez; model aynı bilgiyi farklı "
        "kelimelerle verdiğinde yanlış negatif oluşabilir. Bu yüzden detaylardaki cevaplar da "
        "rapora eklenmiştir.",
    ]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    only = set(sys.argv[1:])
    app = SupportApp(reset_db=True)
    results = []
    for case in CASES:
        if only and case["id"] not in only:
            continue
        print(f"▶ {case['id']} …", flush=True)
        result = run_case(app, case)
        results.append(result)
        print(f"  {mark(result['passed'])} araçlar={result['tools']} süre={result['latency']} sn "
              f"kontroller={result['checks']}")
        print(f"  cevap: {result['answer'][:200]}")
    write_report(results)
    app.db.reset()
    print(f"\nRapor yazıldı: {REPORT.relative_to(ROOT)}")
    print(f"Genel başarı: {sum(r['passed'] for r in results)}/{len(results)}")


if __name__ == "__main__":
    main()
