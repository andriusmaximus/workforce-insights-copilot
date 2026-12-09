# Vendored libraries

Served from this folder so the page loads no third-party URL (strict CSP, works offline).
Downloaded from the npm package via jsDelivr (`build/*.min.js`); verify with `shasum -a 256`.

| File | Package | sha256 |
|---|---|---|
| vega.min.js | vega@5.33.0 | a71f14828abacac82fbe8adb07ce65cbb82561d8eef188053c4a1c09e0164dcb |
| vega-lite.min.js | vega-lite@5.23.0 | 58c27358e26f2d319cf62f45bc17a4c8362f08645001df2ec8d341eee4097c7f |
| vega-embed.min.js | vega-embed@6.29.0 | 12d02acfbe3ec59ef9a37dd4822a2e04e2961b5bbb671bbe661d2221715b99da |
| vega-interpreter.min.js | vega-interpreter@1.2.0 | 13002339c7e6231ef919584cbdf7391b246ea5073f686ffd707c62628b7f87df |

Vega-Lite 5 is pinned on purpose: `nl2sql/charts.py` emits the v5 `$schema`.
`vega-interpreter` evaluates spec expressions without `eval`/`new Function`, so the CSP needs no `unsafe-eval`.
