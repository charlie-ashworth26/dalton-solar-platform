"""
Strip comments, so a source assertion is about CODE and not about prose.

WHY THIS EXISTS. Several suites assert that something is absent from the
frontend - a market name, a hardcoded 'NY', a leaked sample value - by
searching the file. Those checks are the record of real defects and they must
stay. But the comment that explains a removal has to NAME the thing removed,
so a whole-file substring search fails on the very comment documenting the
fix, and the only ways out are to delete the explanation or to weaken the
check. Neither is acceptable: the explanation is why the next reader does not
reintroduce the bug.

So the assertions search executable code, and this is the one place that
decides what "executable" means. It was written four times in four suites
before it was written once here.

BIASED TOWARD FAILING. A trailing comment on a line of code is NOT stripped,
and a block is only opened by a line that STARTS with the opener - so a `/*`
inside a string literal cannot swallow real code. Every ordinary string
literal stays in scope, which matters: a hardcoded value in a string is
exactly the leak these checks are for. The error of this stripper is toward
reporting a hit that is a comment, never toward hiding one that is code.

For Python sources use code_only_py(), which parses and drops docstrings only
- a module that explains itself in its docstring is the normal case, while a
value in any other string literal remains visible.
"""
import ast


def code_only(text):
    """JS / HTML / CSS with whole-line and block comments removed."""
    out = []
    in_block = None                     # "js" or "html" while inside a block
    for line in (text or "").splitlines():
        stripped = line.strip()
        if in_block == "js":
            if "*/" in stripped:
                in_block = None
            continue
        if in_block == "html":
            if "-->" in stripped:
                in_block = None
            continue
        if stripped.startswith("/*") and "*/" not in stripped:
            in_block = "js"
            continue
        if stripped.startswith("<!--") and "-->" not in stripped:
            in_block = "html"
            continue
        if stripped.startswith(("//", "/*", "*", "<!--", "#")):
            continue
        out.append(line)
    return "\n".join(out)


def code_only_py(text):
    """Python with module, class and function docstrings removed.

    Parsed rather than pattern-matched, so a string that merely looks like a
    docstring is kept. Comments go too, because ast.unparse() does not emit
    them.
    """
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)) and ast.get_docstring(node):
            node.body = node.body[1:]
    return ast.unparse(tree)


def markup_only(text):
    """HTML with comments removed but every line of markup kept intact.

    code_only() drops whole lines, which is wrong when a check needs to search
    a markup BLOCK - a <select> and its options - that shares lines with a
    comment. This removes only the comments.
    """
    out = []
    rest = text or ""
    while True:
        start = rest.find("<!--")
        if start < 0:
            out.append(rest)
            break
        out.append(rest[:start])
        end = rest.find("-->", start)
        if end < 0:
            break
        rest = rest[end + 3:]
    return "".join(out)
