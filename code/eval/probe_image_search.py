"""Does Claude actually search the WEB with an IMAGE, or does it look at the
image and then search TEXT it wrote itself?

This is the question that decides whether a Google-Lens-style flow is
possible through the Claude API, so it's worth answering with a live call
rather than from documentation.

The tell is the `server_tool_use` block. When Claude invokes web search, that
block carries the input the server actually received. If the API supported
reverse image search, we'd expect an image reference in there. If it's a
string, then the pipeline is:

    cover photo -> Claude reads it -> Claude writes a text query -> search

...which means search inherits whatever the cover read got wrong, rather
than correcting it.

Run:  python code/eval/probe_image_search.py
Needs ANTHROPIC_API_KEY (environment, or code/raspberry/.env).
Costs roughly a cent or two: one image + a few searches.
"""
from __future__ import annotations
import base64
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_DEFAULT = "20260917_113524.jpg"
COVER = (ROOT / "resource" / "pic" / "Islamic book in CU library" /
         (sys.argv[1] if len(sys.argv) > 1 else _DEFAULT))

# Load the key the same way the gateway does, so there's one place to put it.
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / "code" / "raspberry" / ".env")
except ImportError:
    pass

if not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit(
        "No ANTHROPIC_API_KEY found.\n"
        "Put it in code/raspberry/.env as:  ANTHROPIC_API_KEY=sk-ant-...\n"
        "(that file is gitignored — don't paste the key into chat)"
    )

import anthropic  # noqa: E402

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")


def encode(path: Path) -> str:
    import cv2
    img = cv2.imread(str(path))
    if img is None:
        sys.exit(f"could not read {path}")
    # Downscale: full resolution costs image tokens we don't need for this.
    h, w = img.shape[:2]
    scale = 1400 / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        sys.exit("failed to encode")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def main() -> int:
    client = anthropic.Anthropic(timeout=180.0, max_retries=1)
    b64 = encode(COVER)
    print(f"model  : {MODEL}")
    print(f"cover  : {COVER.name}\n")

    response = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 12}],
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": "image/jpeg", "data": b64}},
                {"type": "text", "text":
                    "This is the cover of a book in a university library. "
                    "Identify it: title, author, and publisher. "
                    "Use web search, and give the source for each fact."},
            ],
        }],
    )

    print("=" * 70)
    print("CONTENT BLOCKS")
    print("=" * 70)
    queries, n_results = [], 0
    for block in response.content:
        t = block.type
        if t == "server_tool_use":
            payload = dict(block.input)
            # Only count real web searches. Dynamic filtering also arrives as
            # server_tool_use (name="code_execution"), and conflating the two
            # inflates the search count -- which is what went wrong first time.
            if block.name == "web_search":
                queries.append(payload)
            print(f"\n[server_tool_use] name={block.name}")
            print(f"   input = {json.dumps(payload, ensure_ascii=False)}")
            print(f"   input types: { {k: type(v).__name__ for k, v in payload.items()} }")
        elif t == "web_search_tool_result":
            content = block.content
            if isinstance(content, list):
                n_results += len(content)
                print(f"\n[web_search_tool_result] {len(content)} results")
                for r in content[:3]:
                    print(f"   - {getattr(r, 'title', '?')[:70]}")
                    print(f"     {getattr(r, 'url', '?')[:90]}")
            else:
                print(f"\n[web_search_tool_result] ERROR: {content}")
        elif t == "text":
            print(f"\n[text]\n{block.text.strip()[:1200]}")

    print("\n" + "=" * 70)
    print("VERDICT")
    print("=" * 70)
    if not queries:
        print("Claude did not invoke web search at all.")
    else:
        any_image = any(
            "image" in json.dumps(q).lower() or "base64" in json.dumps(q).lower()
            for q in queries
        )
        all_text = all(
            all(isinstance(v, str) for v in q.values()) for q in queries
        )
        print(f"searches issued      : {len(queries)}")
        print(f"results returned     : {n_results}")
        print(f"every input is text  : {all_text}")
        print(f"any image in input   : {any_image}")
        print()
        if all_text and not any_image:
            print(">>> TEXT-QUERY SEARCH. Claude read the cover, wrote a query in words,")
            print(">>> and searched that. The image never reached the search engine, so a")
            print(">>> misread cover produces a confident, well-sourced WRONG answer.")
        else:
            print(">>> Something image-shaped reached the search tool — inspect above.")

    u = response.usage
    print(f"\ntokens: in={u.input_tokens} out={u.output_tokens}"
          f"  searches={getattr(getattr(u, 'server_tool_use', None), 'web_search_requests', '?')}")
    print(f"stop_reason: {response.stop_reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
