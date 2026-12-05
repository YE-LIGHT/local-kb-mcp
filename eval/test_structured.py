import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kb


def main():
    body = "JSONLD-BODY " * 30
    page = '<script type="application/ld+json">' + json.dumps(
        {"@type": "Article", "headline": "H", "articleBody": body}
    ) + "</script>"
    got = kb._structured_text(page)
    assert "JSONLD-BODY" in got, got[:80]

    next_page = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        {"props": {"pageProps": {"description": ("NEXT-BODY " * 30)}}}
    ) + "</script>"
    got = kb._structured_text(next_page)
    assert "NEXT-BODY" in got, got[:80]
    print("structured extraction: PASS")


if __name__ == "__main__":
    main()
