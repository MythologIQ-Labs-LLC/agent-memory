"""Evidence-only synthetic retrieval comparison for #850; no governed-runtime changes."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from agentmem_ref.runtime.ranking_policy import admitted_set_bm25, relevance_tokens

MAX_CHUNK = 50
CONTEXT = 120
MAX_RETURNED = 3
OVERLAP_STEP = 38
COHESION = 0.15
STOP = frozenset("a an and as at be by for from has have in is it of on or that the their this to was were with".split())
PROFILE_SHA = "818003d089c16d9cddba951cb5bf517bc373ccaad2c2f7720efe4d17a1c2bb8e"
STRATEGIES = ("fixed_overlap", "recursive", "lexical_cohesion", "hierarchical_table_aware", "heading_navigation")
Span = tuple[int, int]


@dataclass(frozen=True)
class Chunk:
    doc: str
    text: str
    spans: tuple[Span, ...]
    headings: tuple[Span, ...] = ()

    @property
    def rendered(self) -> str:
        return "\n".join(self.text[a:b] for a, b in self.spans)

    @property
    def words(self) -> int:
        return word_count(self.rendered)

    def contains(self, span: Span) -> bool:
        a, b = span
        return any(x <= a and b <= y for x, y in self.spans)

    def intersects(self, span: Span) -> bool:
        a, b = span
        return any(max(x, a) < min(y, b) for x, y in self.spans)


@dataclass(frozen=True)
class Table:
    header: Span
    separator: Span
    rows: tuple[Span, ...]


def word_count(text: str) -> int:
    return len(text.split())


def trim(text: str, a: int, b: int) -> Span:
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def words_in(text: str, span: Span) -> int:
    return word_count(text[span[0]:span[1]])


def windows(text: str, span: Span, size: int, step: int) -> list[Span]:
    if not 0 < step <= size:
        raise ValueError("invalid window size/step")
    a, b = span
    tokens = list(re.finditer(r"\S+", text[a:b]))
    result: list[Span] = []
    for k in range(0, len(tokens), step):
        tail = min(k + size, len(tokens))
        result.append((a + tokens[k].start(), a + tokens[tail - 1].end()))
        if tail == len(tokens):
            break
    return result


def paragraphs(text: str, span: Span) -> list[Span]:
    a, b = span
    result: list[Span] = []
    pos = a
    for sep in re.finditer(r"\n[ \t]*\n+", text[a:b]):
        part = trim(text, pos, a + sep.start())
        if part[0] < part[1]:
            result.append(part)
        pos = a + sep.end()
    part = trim(text, pos, b)
    if part[0] < part[1]:
        result.append(part)
    return result


def sentences(text: str, span: Span) -> list[Span]:
    a, b = span
    result: list[Span] = []
    pos = a
    for sep in re.finditer(r"(?<=[.!?])\s+|\n+", text[a:b]):
        part = trim(text, pos, a + sep.start())
        if part[0] < part[1]:
            result.append(part)
        pos = a + sep.end()
    part = trim(text, pos, b)
    if part[0] < part[1]:
        result.append(part)
    return result


def recursive_units(text: str, span: Span, size: int) -> list[Span]:
    result = []
    for paragraph in paragraphs(text, span):
        if words_in(text, paragraph) <= size:
            result.append(paragraph)
            continue
        for sentence in sentences(text, paragraph):
            if words_in(text, sentence) <= size:
                result.append(sentence)
            else:
                result.extend(windows(text, sentence, size, size))
    return result


def lexical_jaccard(text: str, a: Span, b: Span) -> float:
    lhs = set(relevance_tokens(text[a[0]:a[1]])) - STOP
    rhs = set(relevance_tokens(text[b[0]:b[1]])) - STOP
    return len(lhs & rhs) / len(lhs | rhs) if lhs | rhs else 0.0


def pack(doc: str, text: str, spans: list[Span], headings: tuple[Span, ...] = (), *, semantic: bool = False) -> list[Chunk]:
    result: list[Chunk] = []
    group: list[Span] = []
    for span in spans:
        candidate = Chunk(doc, text, headings + tuple(group) + (span,), headings)
        if group and (candidate.words > MAX_CHUNK or (semantic and lexical_jaccard(text, group[-1], span) < COHESION)):
            result.append(Chunk(doc, text, headings + tuple(group), headings))
            group = []
        group.append(span)
        if Chunk(doc, text, headings + tuple(group), headings).words > MAX_CHUNK:
            raise ValueError("unbounded ordinary chunk")
    if group:
        result.append(Chunk(doc, text, headings + tuple(group), headings))
    return result


def lines(text: str) -> list[Span]:
    return [trim(text, m.start(), m.end()) for m in re.finditer(r"[^\n]+", text)]


def line_text(text: str, span: Span) -> str:
    return text[span[0]:span[1]]


def table_cells(line: str) -> list[str] | None:
    if not (line.startswith("|") and line.endswith("|")):
        return None
    if "\\|" in line:
        raise ValueError("unsupported escaped pipe table")
    return [p.strip() for p in line[1:-1].split("|")]


def tables(text: str) -> list[Table]:
    """Parse conventional pipe tables only; reject malformed/unsupported runs."""
    ll = lines(text)
    result: list[Table] = []
    i = 0
    while i < len(ll):
        raw = line_text(text, ll[i])
        if not raw.startswith("|"):
            i += 1
            continue
        run: list[Span] = [ll[i]]
        i += 1
        while i < len(ll) and line_text(text, ll[i]).startswith("|") and "\n\n" not in text[run[-1][1]:ll[i][0]]:
            run.append(ll[i])
            i += 1
        cells = [table_cells(line_text(text, part)) for part in run]
        if len(cells) < 3 or any(c is None for c in cells):
            raise ValueError("unsupported pipe table; expected header, separator and row")
        width = len(cells[0])
        if width < 2 or any(len(c) != width for c in cells):
            raise ValueError("unsupported ragged table")
        if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells[1]):
            raise ValueError("unsupported table separator")
        result.append(Table(run[0], run[1], tuple(run[2:])))
    return result


def table_chunks(doc: str, text: str, table: Table, headings: tuple[Span, ...]) -> list[Chunk]:
    prefix = headings + (table.header, table.separator)
    result: list[Chunk] = []
    group: list[Span] = []
    for row in table.rows:
        if Chunk(doc, text, prefix + (row,), headings).words > MAX_CHUNK:
            raise ValueError("unsupported atomic table header/row exceeds chunk budget")
        if group and Chunk(doc, text, prefix + tuple(group) + (row,), headings).words > MAX_CHUNK:
            result.append(Chunk(doc, text, prefix + tuple(group), headings))
            group = []
        group.append(row)
    if group:
        result.append(Chunk(doc, text, prefix + tuple(group), headings))
    return result


def sections(text: str) -> list[tuple[tuple[Span, ...], Span]]:
    """ATX heading paths. This deliberately rejects fenced code in this small comparator."""
    if re.search(r"^\s{0,3}(```|~~~)", text, re.MULTILINE):
        raise ValueError("unsupported fenced code in synthetic markdown profile")
    result: list[tuple[tuple[Span, ...], Span]] = []
    active: list[tuple[int, Span]] = []
    pos = 0
    for part in lines(text):
        m = re.match(r"^(#{1,6})\s+\S", line_text(text, part))
        if not m:
            continue
        section = trim(text, pos, part[0])
        if section[0] < section[1]:
            result.append((tuple(s for _, s in active), section))
        level = len(m[1])
        active = [(l, s) for l, s in active if l < level]
        active.append((level, part))
        pos = part[1]
    section = trim(text, pos, len(text))
    if section[0] < section[1]:
        result.append((tuple(s for _, s in active), section))
    return result


def chunk_document(doc: str, text: str, strategy: str) -> list[Chunk]:
    whole = trim(text, 0, len(text))
    if strategy == "whole_document":
        return [Chunk(doc, text, (whole,))]
    if strategy == "fixed_overlap":
        return [Chunk(doc, text, (s,)) for s in windows(text, whole, MAX_CHUNK, OVERLAP_STEP)]
    if strategy == "recursive":
        return pack(doc, text, recursive_units(text, whole, MAX_CHUNK))
    if strategy == "lexical_cohesion":
        pieces = [
            piece for p in paragraphs(text, whole) for sentence in sentences(text, p)
            for piece in ([sentence] if words_in(text, sentence) <= MAX_CHUNK else windows(text, sentence, MAX_CHUNK, MAX_CHUNK))
        ]
        return pack(doc, text, pieces, semantic=True)
    if strategy not in {"hierarchical_table_aware", "heading_navigation"}:
        raise ValueError(strategy)
    result: list[Chunk] = []
    tt = tables(text)
    for headings, section in sections(text):
        size = MAX_CHUNK - sum(words_in(text, s) for s in headings)
        if size <= 0:
            raise ValueError("heading path exceeds chunk budget")
        pos, end = section
        for table in tt:
            if not pos <= table.header[0] < end:
                continue
            if table.rows[-1][1] > end:
                raise ValueError("table spans a section boundary")
            result.extend(pack(doc, text, recursive_units(text, (pos, table.header[0]), size), headings))
            result.extend(table_chunks(doc, text, table, headings))
            pos = table.rows[-1][1]
        result.extend(pack(doc, text, recursive_units(text, (pos, end), size), headings))
    return result


def index_documents(docs: dict[str, str], strategy: str) -> dict[str, Chunk]:
    return {
        f"{doc}:{i:05d}": chunk
        for doc, text in sorted(docs.items())
        for i, chunk in enumerate(chunk_document(doc, text, strategy))
    }


def retrieve(chunks: dict[str, Chunk], query: str, strategy: str) -> list[str]:
    scores = admitted_set_bm25(query, {i: c.rendered for i, c in chunks.items()})
    heading_scores = {}
    if strategy == "heading_navigation":
        keys = {i: (c.doc, c.headings) for i, c in chunks.items()}
        heading_texts = {(c.doc, c.headings): "\n".join(line_text(c.text, s) for s in c.headings) for c in chunks.values()}
        heading_scores = admitted_set_bm25(query, heading_texts)
    def order(i: str):
        hs = heading_scores[keys[i]] if heading_scores else 0
        return (-hs, -scores[i], i)
    ranked = sorted((i for i, score in scores.items() if score > 0), key=order)
    returned: list[str] = []
    remaining = CONTEXT
    for i in ranked:
        if len(returned) >= MAX_RETURNED:
            break
        if strategy != "whole_document" and chunks[i].words > remaining:
            continue
        returned.append(i)
        remaining -= chunks[i].words
    return returned


def gold_groups(documents: dict[str, str], groups: list[dict]) -> list[tuple[str, list[Span]]]:
    result = []
    for g in groups:
        doc = g["document"]
        text = documents[doc]
        spans = []
        for snippet in g["snippets"]:
            if not snippet or text.count(snippet) != 1:
                raise ValueError("gold must be nonempty and uniquely source-grounded")
            a = text.index(snippet)
            spans.append((a, a + len(snippet)))
        if not spans:
            raise ValueError("empty gold group")
        result.append((doc, spans))
    if not result:
        raise ValueError("answerable queries require gold groups")
    return result


def hit(chunk: Chunk, group: tuple[str, list[Span]]) -> bool:
    return chunk.doc == group[0] and all(chunk.contains(s) for s in group[1])


def score_query(chunks: dict[str, Chunk], returned: list[str], gold: list) -> dict:
    hits = [[j for j, group in enumerate(gold) if hit(chunks[i], group)] for i in returned]
    covered = {j for h in hits for j in h}
    return {
        "returned_ids": returned,
        "covered_group_indexes": sorted(covered),
        "covered_groups": len(covered),
        "total_groups": len(gold),
        "group_recall": len(covered) / len(gold),
        "answer_bearing_chunk_precision": sum(bool(h) for h in hits) / len(returned) if returned else 0,
        "all_required_groups": len(covered) == len(gold),
        "rank_one_group_recall": len(hits[0]) / len(gold) if hits else 0,
        "context_words": sum(chunks[i].words for i in returned),
    }


def integrity(chunks: dict[str, Chunk], docs: dict[str, str]) -> dict:
    complete_rows = missing_headers = partial_rows = 0
    for c in chunks.values():
        for t in tables(docs[c.doc]):
            for r in t.rows:
                if c.contains(r):
                    complete_rows += 1
                    missing_headers += not c.contains(t.header)
                elif c.intersects(r):
                    partial_rows += 1
    return {"complete_row_occurrences": complete_rows, "complete_row_missing_header_occurrences": missing_headers, "partial_row_occurrences": partial_rows}


def summary(rows: list[dict]) -> dict:
    return {
        "query_count": len(rows),
        "macro_group_recall": mean(row["group_recall"] for row in rows),
        "macro_answer_bearing_chunk_precision": mean(row["answer_bearing_chunk_precision"] for row in rows),
        "all_required_group_rate": mean(row["all_required_groups"] for row in rows),
        "rank_one_group_recall": mean(row["rank_one_group_recall"] for row in rows),
        "mean_context_words": mean(row["context_words"] for row in rows),
    }


def evaluate(profile: dict) -> dict:
    docs = {d["id"]: d["markdown"] for d in profile["documents"]}
    if len(docs) != len(profile["documents"]):
        raise ValueError("duplicate document id")
    if len({q["id"] for q in profile["queries"]}) != len(profile["queries"]):
        raise ValueError("duplicate query id")
    result = {}
    for strategy in (*STRATEGIES, "whole_document"):
        chunks = index_documents(docs, strategy)
        if strategy != "whole_document" and any(c.words > MAX_CHUNK for c in chunks.values()):
            raise ValueError("chunk budget violated")
        rows = []
        by_family = defaultdict(list)
        for query in profile["queries"]:
            gold = gold_groups(docs, query["required_evidence_groups"])
            returned = retrieve(chunks, query["text"], strategy)
            row = {"query_id": query["id"], "family": query["family"], **score_query(chunks, returned, gold)}
            if strategy != "whole_document" and (row["context_words"] > CONTEXT or len(returned) > MAX_RETURNED):
                raise ValueError("context budget violated")
            rows.append(row)
            by_family[row["family"]].append(row)
        result[strategy] = {
            "budgeted_comparison": strategy != "whole_document",
            "indexed_chunks": len(chunks),
            "indexed_words": sum(c.words for c in chunks.values()),
            "table_integrity": integrity(chunks, docs),
            "aggregate": summary(rows),
            "families": {k: summary(v) for k, v in sorted(by_family.items())},
            "rows": rows,
        }
    return {
        "profile_id": profile["profile_id"],
        "fixture_sha256": PROFILE_SHA,
        "chunk_words": MAX_CHUNK,
        "context_words": CONTEXT,
        "max_returned": MAX_RETURNED,
        "gold_measurement": "literal source span(s) contained in one returned chunk; per-group",
        "unmeasured": ["agentic/LLM", "learned semantic embeddings", "images/OCR/audio/multimodal chunkers", "governed runtime end-to-end", "real external corpus", "latency"],
        "strategies": result,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile", type=Path, default=Path(__file__).parent / "fixtures/850-chunking/profile-v1.json")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    raw = args.profile.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PROFILE_SHA:
        raise ValueError("frozen profile digest mismatch")
    evidence = json.dumps(evaluate(json.loads(raw)), indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(evidence)
    else:
        print(evidence, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
