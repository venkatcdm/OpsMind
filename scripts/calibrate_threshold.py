"""Print top similarity per golden question so the refusal threshold can be set per embedding model.

Usage: python scripts/calibrate_threshold.py  (uses the embedding settings from .env)
"""

import asyncio
import json
from pathlib import Path

import numpy as np

from app.config import get_settings
from app.deps import _build_embedder
from ingest.chunking import chunk_document
from ingest.connectors.seed import SeedConnector


async def main() -> None:
    settings = get_settings()
    embedder = await _build_embedder(settings)
    docs = await SeedConnector(settings.seed_runbooks_dir).list_documents()
    chunks = [c for d in docs for c in chunk_document(d, settings.chunk_size, settings.chunk_overlap)]
    chunk_vecs = np.asarray(await embedder.embed_texts([c.text for c in chunks]))
    cases = json.loads((Path(__file__).parent.parent / "evals" / "golden.json").read_text("utf-8"))
    cases = [c for c in cases if c["expect"] in ("cite", "refuse")]
    q_vecs = np.asarray([await embedder.embed_query(c["question"]) for c in cases])
    sims = q_vecs @ chunk_vecs.T
    print(f"embedder: {getattr(embedder, 'model_name', type(embedder).__name__)}")
    for case, row in sorted(zip(cases, sims, strict=True), key=lambda x: -x[1].max()):
        best = chunks[int(row.argmax())]
        print(f"{row.max():.3f}  {case['expect']:<7} {case['question'][:60]:<60} -> {best.title}")


if __name__ == "__main__":
    asyncio.run(main())