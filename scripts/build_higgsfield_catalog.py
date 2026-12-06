"""Build higgsfield_mcp/catalog.json from Higgsfield's full documentation.

Usage:
    curl -sS https://docs.higgsfield.ai/docs/llms-full.txt -o llms-full.txt
    python scripts/build_higgsfield_catalog.py llms-full.txt higgsfield_mcp/catalog.json

Every model page of the documentation gives an "Endpoint ID", usage notes, the
complete input JSON schema and the output field of a completed request. This
script copies them as they are: nothing is invented or filtered out.
"""

import json
import re
import sys

DOCS = "https://docs.higgsfield.ai"


def parse(text: str) -> list:
    # Pages start with "# Title" followed by a "Source: <url>" line.
    pages = re.split(r"\n(?=# [^\n]+\nSource: )", text)
    models = []
    for page in pages:
        endpoint = re.search(r"\*\*Endpoint ID:\*\* `([^`]+)`", page)
        if not endpoint:
            continue
        title = page.split("\n", 1)[0].lstrip("# ").strip()
        source = re.search(r"^Source: (\S+)", page, re.M)
        method = re.search(r"\*\*Endpoint:\*\* `(GET|POST|PUT|DELETE)", page)

        schema = None
        block = re.search(
            r"Complete JSON schema\n((?:>[^\n]*\n)+)", page
        )
        if block:
            lines = [re.sub(r"^> ?", "", line) for line in block.group(1).splitlines()]
            body = "\n".join(lines)
            js = re.search(r"```json[^\n]*\n(.*?)\n```", body, re.S)
            if js:
                schema = json.loads(js.group(1))

        notes = []
        usage = re.search(r"## Usage notes\n\n(.*?)\n\n## ", page, re.S)
        if usage:
            notes = [
                re.sub(r"^\* ", "", n).strip()
                for n in usage.group(1).split("\n")
                if n.strip().startswith("*")
            ]

        # Output type, from the "completed" example of the Response section.
        output = "unknown"
        response = page.split("## Response", 1)[-1]
        for field, kind in (('"video"', "video"), ('"images"', "image"), ('"audio"', "audio")):
            if field in response:
                output = kind
                break

        models.append(
            {
                "endpoint": endpoint.group(1),
                "title": title.replace(" API", ""),
                "method": method.group(1) if method else "POST",
                "output": output,
                "docs": source.group(1) if source else None,
                "notes": notes,
                "schema": schema,
            }
        )
    return models


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    with open(src, encoding="utf-8") as f:
        models = parse(f.read())
    models.sort(key=lambda m: m["endpoint"])
    with open(dst, "w", encoding="utf-8") as f:
        json.dump({"source": f"{DOCS}/docs/llms-full.txt", "models": models}, f, indent=1, ensure_ascii=False)
        f.write("\n")
    missing = [m["endpoint"] for m in models if m["schema"] is None]
    print(f"{len(models)} models written to {dst}; without schema: {missing}")


if __name__ == "__main__":
    main()
