"""Phase 0 sanity check: is Ollama running, and are both models pulled?

Run from the project root:  python -m scripts.check_ollama
"""

import sys
import time

from app.core.config import get_settings
from app.llm.factory import get_llm


def main() -> int:
    s = get_settings()
    llm = get_llm()

    print(f"Ollama URL : {s.ollama_base_url}")
    print(f"Chat model : {s.chat_model}")
    print(f"Embed model: {s.embed_model}\n")

    if not llm.health():
        print("FAIL: cannot reach Ollama. Is the Ollama app running?")
        return 1
    print("OK: Ollama is reachable")

    try:
        t = time.time()
        reply = llm.generate(
            [{"role": "user", "content": "In one short sentence, what is an admission chatbot?"}]
        )
        print(f"OK: chat model replied in {time.time() - t:.1f}s -> {reply.strip()}")
    except Exception as e:
        print(f"FAIL: chat model error: {e}\n  Fix: ollama pull {s.chat_model}")
        return 1

    try:
        vecs = llm.embed(["fee structure", "கட்டணம்", "शुल्क"])
        print(f"OK: embeddings work (dimension = {len(vecs[0])}, texts = {len(vecs)})")
    except Exception as e:
        print(f"FAIL: embedding model error: {e}\n  Fix: ollama pull {s.embed_model}")
        return 1

    print("\nAll good. Phase 0 complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
