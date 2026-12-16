# yosefactory

Personal AI factory, **v2**. Restarted from scratch on 2026-12-03; nothing is built yet.

- v1 (Aug 2026, `take_turn` engine) is preserved at tag `yosefactory-v1-final`; a2sdlc (Jan–Apr 2026) at `a2sdlc-final`.
- Design record: the a2kay vault, project `project/ai-factory`. Start with `decision/371` (the restart) and
  `doc/factory-v2-requirements-2026-12-03`.
- Built on the shelf (`github.com/yoselabs/shelf`), onboarded with `blueprint init`.

## Design knowledge base (ogy)

The design is kept as an [ogy](https://github.com/yoselabs/ogy) requirements knowledge base in `docs/kb/`. Nothing is built yet; every entry is a proposal until the owner answers it.

- Read with `ogy glossary`, `ogy status`, `ogy find <words>`, `ogy show <address>`. Change only through `ogy put`, never by hand.
- Areas: `product/factory` (why and what), `product/workflow` (format v0 to v0.2 choices), `product/evaluation` (replay, reflection), `product/lineage` (retired factories), `product/shared` (terms).
- The owner answers with `ogy review`. ogy needs Python 3.15 and uv 0.13 or newer.
- Longer prose (story, component map, anatomy, research) stays in the a2kay vault; decisions here name their vault source in `context`.
