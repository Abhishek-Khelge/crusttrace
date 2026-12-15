"""Check the setup before the demo:  python -m crusttrace.doctor"""
from __future__ import annotations

import asyncio
import os
import time

from . import config, llm, memory


async def main():
    key = config.AISA_API_KEY
    print(f"AISA_API_KEY: {'set (' + key[:7] + '...)' if key else 'MISSING'}")
    print(f"Agent model: {config.AGENT_MODEL}   fast model: {config.FAST_MODEL}")
    print(f"Cognee LLM: {os.environ.get('LLM_PROVIDER')} {os.environ.get('LLM_MODEL')} @ {os.environ.get('LLM_ENDPOINT')}")
    print(f"Cognee embeddings: {os.environ.get('EMBEDDING_PROVIDER')} {os.environ.get('EMBEDDING_MODEL')}")
    print(f"Ontology: {os.environ.get('ONTOLOGY_FILE_PATH')}")
    print(f"MOCK_LLM={config.MOCK_LLM} MOCK_MEMORY={config.MOCK_MEMORY}")

    t0 = time.time()
    try:
        out = await llm.chat("Reply with the word pong.", "ping", max_tokens=5)
        print(f"[ok] LLM replied {out.strip()!r} in {time.time() - t0:.1f}s")
    except Exception as exc:
        print(f"[FAIL] LLM call: {exc}")
        print("       Check AGENT_MODEL against: curl https://api.aisa.one/v1/models -H 'Authorization: Bearer $AISA_API_KEY'")
        return

    t0 = time.time()
    try:
        await memory.remember("SHIFT id=doctor-01-2026-12-15-lunch | store=doctor-01 | sauce_lot=B-999", "doctor_check")
        print(f"[ok] Cognee remember in {time.time() - t0:.1f}s")
        texts = await memory.recall_chunks("SHIFT store=doctor-01", ["doctor_check"])
        ok = any("B-999" in t for t in texts)
        print(f"[{'ok' if ok else 'FAIL'}] Cognee recall returned {len(texts)} chunk(s); record found: {ok}")
        ans = await memory.recall_answer("Which sauce lot did doctor-01 use?", ["doctor_check"])
        print(f"[ok] Cognee graph answer: {ans[:160]!r}")
        await memory.forget_dataset("doctor_check")
    except Exception as exc:
        print(f"[FAIL] Cognee: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
