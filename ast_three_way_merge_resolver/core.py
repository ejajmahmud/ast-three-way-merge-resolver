"""Core Python AST-aware three-way merge resolver with line-level conflict fallback."""
import ast
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Set, Tuple


@dataclass
class MergeConflict:
    symbol: str
    kind: str
    reason: str
    base_code: str
    ours_code: str
    theirs_code: str


@dataclass
class MergeResult:
    merged_code: str
    clean: bool
    conflicts: List[MergeConflict] = field(default_factory=list)
    auto_resolved_symbols: List[str] = field(default_factory=list)
    import_summary: Dict[str, int] = field(default_factory=dict)


@dataclass
class _Block:
    key: str
    kind: str
    source: str
    norm: str
    node: ast.AST


def _slice_node_source(lines: List[str], node: ast.AST) -> str:
    start = node.lineno
    decs = getattr(node, "decorator_list", None)
    if decs:
        start = min([start] + [d.lineno for d in decs])
    end = getattr(node, "end_lineno", node.lineno)
    return "\n".join(lines[start - 1 : end])


def _normalize_ast(node: ast.AST) -> str:
    return ast.dump(node, annotate_fields=True, include_attributes=False)


def _node_key(node: ast.AST, index: int) -> Tuple[str, str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return (f"def:{node.name}", "function")
    if isinstance(node, ast.ClassDef):
        return (f"class:{node.name}", "class")
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return (f"assign:{node.targets[0].id}", "assign")
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return (f"assign:{node.target.id}", "assign")
    if (
        index == 0
        and isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ):
        return ("docstring:__module__", "docstring")
    return (f"stmt:{index}:{_normalize_ast(node)[:48]}", "statement")


def _extract_imports_and_blocks(source: str) -> Tuple[List[str], Dict[str, _Block], List[str]]:
    tree = ast.parse(source)
    lines = source.splitlines()
    imports: List[str] = []
    blocks: Dict[str, _Block] = {}
    order: List[str] = []
    seen_imports: Set[str] = set()

    for idx, node in enumerate(tree.body):
        if isinstance(node, ast.Import):
            for alias in node.names:
                stmt = f"import {alias.name}" + (f" as {alias.asname}" if alias.asname else "")
                if stmt not in seen_imports:
                    seen_imports.add(stmt)
                    imports.append(stmt)
            continue
        if isinstance(node, ast.ImportFrom):
            mod = "." * node.level + (node.module or "")
            for alias in node.names:
                stmt = f"from {mod} import {alias.name}" + (f" as {alias.asname}" if alias.asname else "")
                if stmt not in seen_imports:
                    seen_imports.add(stmt)
                    imports.append(stmt)
            continue

        key, kind = _node_key(node, idx)
        if key in blocks:
            key = f"{key}#{idx}"
        src = _slice_node_source(lines, node)
        blocks[key] = _Block(key=key, kind=kind, source=src, norm=_normalize_ast(node), node=node)
        order.append(key)

    return imports, blocks, order


def _merge_import_lists(
    base_imp: List[str], ours_imp: List[str], theirs_imp: List[str]
) -> Tuple[List[str], Dict[str, int]]:
    base_set = set(base_imp)
    ours_set = set(ours_imp)
    theirs_set = set(theirs_imp)

    removed_by_ours = base_set - ours_set
    removed_by_theirs = base_set - theirs_set
    added_by_ours = ours_set - base_set
    added_by_theirs = theirs_set - base_set

    kept_from_base = [
        imp for imp in base_imp if imp not in removed_by_ours and imp not in removed_by_theirs
    ]
    merged_list = list(kept_from_base)
    seen = set(merged_list)
    for imp in ours_imp + theirs_imp:
        if imp in (added_by_ours | added_by_theirs) and imp not in seen:
            seen.add(imp)
            merged_list.append(imp)
    merged_list.sort(key=lambda s: (0 if s.startswith("import ") else 1, s))
    summary = {
        "base": len(base_imp),
        "added": len(added_by_ours | added_by_theirs),
        "removed": len(removed_by_ours | removed_by_theirs),
        "total": len(merged_list),
    }
    return merged_list, summary


def _line_three_way_merge(base: str, ours: str, theirs: str) -> Tuple[str, bool]:
    base_lines = base.splitlines()
    ours_lines = ours.splitlines()
    theirs_lines = theirs.splitlines()

    if ours == theirs:
        return ours, True
    if ours == base:
        return theirs, True
    if theirs == base:
        return ours, True

    sm_o = SequenceMatcher(None, base_lines, ours_lines)
    sm_t = SequenceMatcher(None, base_lines, theirs_lines)
    edits_o = [op for op in sm_o.get_opcodes() if op[0] != "equal"]
    edits_t = [op for op in sm_t.get_opcodes() if op[0] != "equal"]

    # Non-overlapping hunk merge when base spans are disjoint
    combined: List[Tuple[int, int, List[str]]] = []
    for tag, i1, i2, j1, j2 in edits_o:
        combined.append((i1, i2, ours_lines[j1:j2]))
    for tag, i1, i2, j1, j2 in edits_t:
        for oi1, oi2, _ in combined:
            if not (i2 <= oi1 or i1 >= oi2) and not (i1 == i2 == oi1 == oi2):
                # Overlapping edits -> conflict markers
                marked = "\n".join(
                    ["<<<<<<< ours"] + ours_lines + ["======="] + theirs_lines + [">>>>>>> theirs"]
                )
                return marked, False
        combined.append((i1, i2, theirs_lines[j1:j2]))

    combined.sort(key=lambda x: (x[0], x[1]))
    out: List[str] = []
    pos = 0
    for i1, i2, rep in combined:
        if i1 < pos:
            marked = "\n".join(
                ["<<<<<<< ours"] + ours_lines + ["======="] + theirs_lines + [">>>>>>> theirs"]
            )
            return marked, False
        out.extend(base_lines[pos:i1])
        out.extend(rep)
        pos = i2
    out.extend(base_lines[pos:])
    return "\n".join(out), True


class AstThreeWayMerger:
    """Performs AST-aware three-way merges of Python source files."""

    def _merge_class_blocks(
        self,
        key: str,
        b_blk: _Block,
        o_blk: _Block,
        t_blk: _Block,
        conflicts: List[MergeConflict],
        resolved: List[str],
    ) -> str:
        b_cls = b_blk.node
        o_cls = o_blk.node
        t_cls = t_blk.node
        if not (
            isinstance(b_cls, ast.ClassDef)
            and isinstance(o_cls, ast.ClassDef)
            and isinstance(t_cls, ast.ClassDef)
        ):
            merged, ok = _line_three_way_merge(b_blk.source, o_blk.source, t_blk.source)
            if not ok:
                conflicts.append(MergeConflict(key, "class", "Conflicting edits", b_blk.source, o_blk.source, t_blk.source))
            return merged

        # Verify class header (name, bases, keywords, decorators) compatibility
        b_hdr = (
            [_normalize_ast(x) for x in b_cls.bases],
            [_normalize_ast(x) for x in b_cls.keywords],
            [_normalize_ast(x) for x in b_cls.decorator_list],
        )
        o_hdr = (
            [_normalize_ast(x) for x in o_cls.bases],
            [_normalize_ast(x) for x in o_cls.keywords],
            [_normalize_ast(x) for x in o_cls.decorator_list],
        )
        t_hdr = (
            [_normalize_ast(x) for x in t_cls.bases],
            [_normalize_ast(x) for x in t_cls.keywords],
            [_normalize_ast(x) for x in t_cls.decorator_list],
        )
        if o_hdr != b_hdr and t_hdr != b_hdr and o_hdr != t_hdr:
            marked = f"<<<<<<< ours\n{o_blk.source}\n=======\n{t_blk.source}\n>>>>>>> theirs"
            conflicts.append(
                MergeConflict(key, "class", "Conflicting class signature/decorators", b_blk.source, o_blk.source, t_blk.source)
            )
            return marked

        header_src = o_blk.source if o_hdr != b_hdr else t_blk.source
        header_line = header_src.splitlines()[0]
        # Preserve decorators if present
        header_lines: List[str] = []
        for ln in header_src.splitlines():
            header_lines.append(ln)
            if ln.lstrip().startswith("class "):
                break

        def extract_members(cls_node: ast.ClassDef, full_src: str) -> Tuple[Dict[str, _Block], List[str]]:
            lines = full_src.splitlines()
            start_line = cls_node.lineno
            decs = cls_node.decorator_list
            if decs:
                start_line = min([start_line] + [d.lineno for d in decs])
            m_blocks: Dict[str, _Block] = {}
            m_order: List[str] = []
            for idx, m in enumerate(cls_node.body):
                mkey, mkind = _node_key(m, idx)
                m_start = m.lineno
                m_decs = getattr(m, "decorator_list", None)
                if m_decs:
                    m_start = min([m_start] + [d.lineno for d in m_decs])
                m_end = getattr(m, "end_lineno", m.lineno)
                rel_s = m_start - start_line
                rel_e = m_end - start_line
                msrc = "\n".join(lines[rel_s : rel_e + 1])
                if mkey in m_blocks:
                    mkey = f"{mkey}#{idx}"
                m_blocks[mkey] = _Block(mkey, mkind, msrc, _normalize_ast(m), m)
                m_order.append(mkey)
            return m_blocks, m_order

        bm, bo = extract_members(b_cls, b_blk.source)
        om, oo = extract_members(o_cls, o_blk.source)
        tm, to = extract_members(t_cls, t_blk.source)

        merged_members, _, _ = self._merge_block_maps(
            bm, bo, om, oo, tm, to, conflicts, resolved, prefix=f"{b_cls.name}."
        )
        resolved.append(key)
        return "\n".join(header_lines) + "\n" + "\n\n".join(merged_members)

    def _merge_block_maps(
        self,
        bm: Dict[str, _Block],
        bo: List[str],
        om: Dict[str, _Block],
        oo: List[str],
        tm: Dict[str, _Block],
        to: List[str],
        conflicts: List[MergeConflict],
        resolved: List[str],
        prefix: str = "",
    ) -> Tuple[List[str], int, int]:
        all_keys: List[str] = []
        seen: Set[str] = set()
        for k in bo + oo + to:
            if k not in seen:
                seen.add(k)
                all_keys.append(k)

        out: List[str] = []
        for k in all_keys:
            b = bm.get(k)
            o = om.get(k)
            t = tm.get(k)
            sym = f"{prefix}{k}"

            if b is None:
                if o is not None and t is None:
                    out.append(o.source)
                    resolved.append(sym)
                elif t is not None and o is None:
                    out.append(t.source)
                    resolved.append(sym)
                elif o is not None and t is not None:
                    if o.norm == t.norm:
                        out.append(o.source)
                        resolved.append(sym)
                    else:
                        out.append(f"<<<<<<< ours\n{o.source}\n=======\n{t.source}\n>>>>>>> theirs")
                        conflicts.append(
                            MergeConflict(sym, o.kind, "Both agents added different definitions", "", o.source, t.source)
                        )
                continue

            # Existed in base
            if o is None and t is None:
                resolved.append(sym)
                continue
            if o is None:
                if t is not None and t.norm == b.norm:
                    resolved.append(sym)  # Deleted in ours, unchanged in theirs
                elif t is not None:
                    out.append(f"<<<<<<< ours\n=======\n{t.source}\n>>>>>>> theirs")
                    conflicts.append(
                        MergeConflict(sym, b.kind, "Deleted in ours, modified in theirs", b.source, "", t.source)
                    )
                continue
            if t is None:
                if o.norm == b.norm:
                    resolved.append(sym)  # Deleted in theirs, unchanged in ours
                else:
                    out.append(f"<<<<<<< ours\n{o.source}\n=======\n>>>>>>> theirs")
                    conflicts.append(
                        MergeConflict(sym, b.kind, "Modified in ours, deleted in theirs", b.source, o.source, "")
                    )
                continue

            if o.norm == t.norm:
                out.append(o.source)
                if o.norm != b.norm:
                    resolved.append(sym)
            elif o.norm == b.norm:
                out.append(t.source)
                resolved.append(sym)
            elif t.norm == b.norm:
                out.append(o.source)
                resolved.append(sym)
            else:
                if b.kind == "class" and prefix == "":
                    out.append(self._merge_class_blocks(sym, b, o, t, conflicts, resolved))
                else:
                    merged_body, ok = _line_three_way_merge(b.source, o.source, t.source)
                    out.append(merged_body)
                    if ok:
                        resolved.append(sym)
                    else:
                        conflicts.append(
                            MergeConflict(sym, b.kind, "Overlapping edits inside symbol", b.source, o.source, t.source)
                        )

        return out, len(resolved), len(conflicts)

    def merge(self, base: str, ours: str, theirs: str) -> MergeResult:
        """Merges three versions of Python source code using AST awareness."""
        try:
            b_imp, bm, bo = _extract_imports_and_blocks(base)
            o_imp, om, oo = _extract_imports_and_blocks(ours)
            t_imp, tm, to = _extract_imports_and_blocks(theirs)
        except SyntaxError as exc:
            merged, ok = _line_three_way_merge(base, ours, theirs)
            conflicts = [] if ok else [
                MergeConflict("<module>", "syntax_fallback", f"SyntaxError: {exc.msg}", base, ours, theirs)
            ]
            return MergeResult(merged_code=merged + ("\n" if merged and not merged.endswith("\n") else ""), clean=ok, conflicts=conflicts)

        merged_imports, imp_summary = _merge_import_lists(b_imp, o_imp, t_imp)
        conflicts: List[MergeConflict] = []
        resolved: List[str] = []

        # Keep module docstring first if present
        merged_blocks, _, _ = self._merge_block_maps(bm, bo, om, oo, tm, to, conflicts, resolved)
        sections: List[str] = []
        if merged_blocks and merged_blocks[0].lstrip().startswith(('"""', "'" * 3)):
            sections.append(merged_blocks.pop(0))
        if merged_imports:
            sections.append("\n".join(merged_imports))
        sections.extend(merged_blocks)

        final_code = "\n\n".join(s for s in sections if s)
        if final_code and not final_code.endswith("\n"):
            final_code += "\n"

        return MergeResult(
            merged_code=final_code,
            clean=len(conflicts) == 0,
            conflicts=conflicts,
            auto_resolved_symbols=resolved,
            import_summary=imp_summary,
        )
