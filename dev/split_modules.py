#! /usr/bin/env python3
"""Split a big firmware module so only the code in use takes up RAM.

The build (dev/build.py) runs this on every module listed in SPLIT. The source
stays one ordinary file. In the build, backend.py becomes:

  backend.py      always loaded. Keeps the functions named in `keep`, the module's
                  own variables, and, like a C header, a short stand-in for each
                  function that moved out and is called from somewhere else.
  backend_1.py    the functions that moved out, packed in order into files that
  backend_2.py    fill one 4 KB flash block each once they are compiled.
  ...

src/common/on_demand.py loads a part when one of its functions or routes is
needed, and drops it again when it is not.

A function in a part uses the module's variables through the module, so there is
still only one copy of them. Its imports and const() values are copied along.

To split another module, add it to SPLIT. To see what a split looks like:

    python dev/split_modules.py src/common/backend.py some_folder
"""

import argparse
import ast
import builtins
import copy
import hashlib
import os
import re
import subprocess
import sys
import tempfile

BLOCK = 4096
# mpy-cross puts the path of the file it compiles in the result, and the build folder's
# path can be longer than the bare file name that is measured here
PATH_ALLOWANCE = 64

SPLIT = {
    "backend.py": {
        "keep": (
            # runs for every request, or all the time
            "route_wrapper",
            "wrap_route",
            "add_route",
            "cool_down",
            "require_auth",
            "hmac_sha256",
            "random_hex",
            "get_content_type",
            "create_file_handler",
            "four_oh_four",
            "redirect",
            "add_app_mode_routes",  # its route stays registered, which would keep a whole part in RAM
            "go",
            "connect_to_wifi",
            # An update replaces the parts on flash while the old firmware still
            # runs. These have to work until the restart, or to try again.
            "get_challenge",
            "app_version",
            "app_updates_available",
            "app_apply_update",
            "app_reboot",
        ),
        # asked for by every page, or over and over while one is open: kept together, so
        # an open page needs as few parts as possible
        "first": (
            "app_game_status",
            "app_game_name",
            "app_install_fault",
            "app_getPeers",
            "get_scoreboard",
            "app_leaderBoardRead",
            "app_tournamentRead",
            "app_getClaimableScores",
            "app_getPlayers",
            "app_personal_bests",
        ),
    },
}


class SplitError(Exception):
    pass


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
HOME = "_home"  # what a part calls the module it came from


def _arguments(args):
    found = args.posonlyargs + args.args + args.kwonlyargs + [a for a in (args.vararg, args.kwarg) if a]
    return {a.arg for a in found}


def _bound_names(function):
    """The names a function binds itself, and the ones it declares global."""
    bound, declared = _arguments(function.args), set()

    def visit(node):
        if isinstance(node, FUNCTIONS + (ast.ClassDef,)):
            bound.add(node.name)
            return  # what is inside is a scope of its own
        if isinstance(node, ast.Lambda) or isinstance(node, COMPREHENSIONS):
            return
        if isinstance(node, ast.Global):
            declared.update(node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.NamedExpr, ast.Match)):
            raise SplitError(f"line {node.lineno}: {type(node).__name__} is not supported in a split module")
        for child in ast.iter_child_nodes(node):
            visit(child)

    for statement in function.body:
        visit(statement)
    return bound - declared


class _Globals(ast.NodeTransformer):
    """Walks a function and hands every use of a module-level name to `use`,
    which returns the node to put there instead (or the same node)."""

    def __init__(self, use):
        self.use = use
        self.scopes = []

    def visit_Name(self, node):
        if any(node.id in scope for scope in self.scopes):
            return node
        return self.use(node)

    def visit_Global(self, node):
        return None  # the names become attributes of the module

    def _function(self, node):
        # defaults, annotations and decorators belong to the scope around the function
        node.decorator_list = [self.visit(d) for d in node.decorator_list]
        self._defaults(node.args)
        node.returns = None
        self.scopes.append(self._scope(node))
        body = []
        for statement in node.body:
            statement = self.visit(statement)
            if statement is not None:
                body.append(statement)
        node.body = body or [ast.Pass()]
        self.scopes.pop()
        return node

    def _scope(self, node):
        bound = _bound_names(node)
        # a name this function declares global hides one of the same name further out
        for inner in ast.walk(node):
            if isinstance(inner, ast.Global) and any(name in scope for scope in self.scopes for name in inner.names):
                raise SplitError(f"line {inner.lineno}: global name is also a local of the function around it")
        return bound

    def _defaults(self, args):
        args.defaults = [self.visit(d) for d in args.defaults]
        args.kw_defaults = [d and self.visit(d) for d in args.kw_defaults]
        for arg in args.posonlyargs + args.args + args.kwonlyargs:
            arg.annotation = None

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def visit_Lambda(self, node):
        self._defaults(node.args)
        self.scopes.append(_arguments(node.args))
        node.body = self.visit(node.body)
        self.scopes.pop()
        return node

    def visit_ClassDef(self, node):
        raise SplitError(f"line {node.lineno}: a class inside a function is not supported in a split module")

    def _comprehension(self, node):
        targets = {n.id for g in node.generators for n in ast.walk(g.target) if isinstance(n, ast.Name)}
        node.generators[0].iter = self.visit(node.generators[0].iter)
        first = node.generators[0].iter
        self.scopes.append(targets)
        self.generic_visit(node)
        self.scopes.pop()
        node.generators[0].iter = first
        return node

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _comprehension


def globals_used(function):
    """Every module-level name a function reads or sets."""
    used = set()

    def use(node):
        used.add(node.id)
        return node

    _Globals(use).visit(copy.deepcopy(function))
    return used


def compiled_size(source, name="part.py"):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(source)
        result = subprocess.run(["mpy-cross", "-O3", "-s", name, "-o", path + ".mpy", path], capture_output=True, text=True)
        if result.returncode:
            raise SplitError(f"mpy-cross could not compile {name}:\n{result.stderr}")
        return os.path.getsize(path + ".mpy")


class Module:
    def __init__(self, name, source, keep=(), first=()):
        self.name = name
        self.tree = ast.parse(source)
        self.imports, self.consts, self.functions, self.variables = {}, {}, {}, set()
        for node in self.tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    one = copy.copy(node)
                    one.names = [alias]
                    self.imports[(alias.asname or alias.name).split(".")[0]] = one
            elif isinstance(node, FUNCTIONS):
                if node.name in self.functions:
                    raise SplitError(f"{node.name} is defined twice")
                self.functions[node.name] = node
            elif self._is_const(node):
                self.consts[node.targets[0].id] = node
            else:
                self.variables |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        for wanted in tuple(keep) + tuple(first):
            if wanted not in self.functions:
                raise SplitError(f"{name}.py has no function {wanted}, which dev/split_modules.py names")

        # (path, the options add_route was given) of each function that is a route
        self.routes = {}
        moved = []
        for function in self.functions.values():
            if function.name not in keep and self._can_move(function):
                moved.append(function.name)
        self.moved = [n for n in first if n in moved] + [n for n in moved if n not in first]
        self.uses = {n: globals_used(f) for n, f in self.functions.items()}

    @staticmethod
    def _is_const(node):
        """`_NAME = const(...)`: the compiler puts the value in the code, the name does not exist on the board."""
        return (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id.startswith("_")
            and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", None) == "const"
        )

    def _can_move(self, function):
        # a list or dict as a default is how a function keeps state between calls
        # (`def f(state=[0])`), and it would be forgotten with the part
        defaults = function.args.defaults + [d for d in function.args.kw_defaults if d]
        if not all(isinstance(d, (ast.Constant, ast.UnaryOp)) for d in defaults):
            return False
        if not function.decorator_list:
            return True
        decorator = function.decorator_list[0]
        is_route = len(function.decorator_list) == 1 and isinstance(decorator, ast.Call) and getattr(decorator.func, "id", None) == "add_route"
        if not is_route or len(decorator.args) != 1 or not isinstance(decorator.args[0], ast.Constant):
            return False
        self.routes[function.name] = (decorator.args[0].value, decorator.keywords)
        return True

    def part_source(self, names, build):
        """The code of one part, holding the functions `names`."""
        imports, consts = {}, {}
        home = [False]

        def use(node):
            name = node.id
            if name == HOME:
                raise SplitError(f"{self.name}.py may not use the name {HOME}")
            if name in names:
                return node
            changed = not isinstance(node.ctx, ast.Load)
            if name in self.consts and not changed:
                add_const(name)
                return node
            if name in self.imports and not changed:
                imports[name] = self.imports[name]
                return node
            if name in self.functions or name in self.variables or changed:
                home[0] = True
                return ast.Attribute(value=ast.Name(id=HOME, ctx=ast.Load()), attr=name, ctx=node.ctx)
            if not hasattr(builtins, name) and name not in ("const",):
                raise SplitError(f"line {node.lineno}: {name} is not defined in {self.name}.py")
            return node

        def add_const(name):
            if name in consts:
                return
            for inner in ast.walk(self.consts[name].value):
                if isinstance(inner, ast.Name) and inner.id in self.consts:
                    add_const(inner.id)
                elif isinstance(inner, ast.Name) and inner.id in self.imports:
                    imports[inner.id] = self.imports[inner.id]
            consts[name] = self.consts[name]

        functions, routes = [], []
        for name in names:
            function = copy.deepcopy(self.functions[name])
            function.decorator_list = []
            if len(function.body) > 1 and isinstance(function.body[0], ast.Expr) and isinstance(function.body[0].value, ast.Constant):
                function.body = function.body[1:]  # the docstring
            functions.append(ast.unparse(_Globals(use).visit(function)))
            if name in self.routes:
                path, options = self.routes[name]
                home[0] = True
                arguments = "".join(f", {o.arg}={ast.unparse(o.value)}" for o in options)
                routes.append(f"    if path == {path!r}:\n        return {HOME}.wrap_route(path, {name}{arguments})")

        lines = [f"# Part of {self.name}.py, split off by dev/split_modules.py"]
        lines += [ast.unparse(node) for node in imports.values()]
        if home[0]:
            lines.append(f"import {self.name} as {HOME}")
        lines += [ast.unparse(node) for node in consts.values()]
        lines.append(f"BUILD = {build}")
        lines += functions
        if routes:
            lines.append("def route(path):\n" + "\n".join(routes))
        return "\n\n".join(lines) + "\n"

    def pack(self, build):
        """Fill each part with as many functions, in order, as fit in a flash block."""
        parts, left = [], list(self.moved)
        while left:
            fits, too_many = 0, len(left) + 1
            while too_many - fits > 1:
                middle = (fits + too_many) // 2
                if compiled_size(self.part_source(left[:middle], build)) <= BLOCK - PATH_ALLOWANCE:
                    fits = middle
                else:
                    too_many = middle
            fits = fits or 1  # one function bigger than a block gets a part to itself
            parts.append(left[:fits])
            left = left[fits:]
        return parts

    def resident_source(self, parts, build, called_from_outside):
        """The module that stays loaded: what did not move, the stand-ins, and which part has which route."""
        number = {name: i for i, names in enumerate(parts, 1) for name in names}
        needed = {n for n in self.moved if n in called_from_outside}
        for user, uses in self.uses.items():
            needed |= {n for n in uses if n in number and number[n] != number.get(user)}
        # code at the top level of the module
        for node in self.tree.body:
            if not isinstance(node, FUNCTIONS):
                needed |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in number}

        lines = [f"# {self.name}.py after dev/split_modules.py moved some of it to {self.name}_1.py and on"]
        if needed:
            lines.append("from on_demand import part as _part")
        for node in self.tree.body:
            if not (isinstance(node, FUNCTIONS) and node.name in number):
                lines.append(ast.unparse(node))
            elif node.name in needed:
                lines.append(f"def {node.name}(*args, **kwargs):\n    return _part('{self.name}_{number[node.name]}', {build}).{node.name}(*args, **kwargs)")
        routes = [(self.routes[n][0], number[n]) for names in parts for n in names if n in self.routes]
        prefix = os.path.commonprefix([path for path, _ in routes])
        index = "\n" + "".join(f"{path[len(prefix):]} {i}\n" for path, i in routes)
        lines.append("import on_demand")
        lines.append(f"on_demand.add_module('{self.name}', {build}, {len(parts)}, {prefix!r}, {index!r})")
        lines.append("del on_demand")
        return "\n\n".join(lines) + "\n", sorted(needed)


def names_used_elsewhere(folder, module):
    """Every name the other files of the build take from `module`."""
    used = set()
    for root, _, files in os.walk(folder):
        for file in files:
            if not file.endswith(".py") or (root == folder and file == module + ".py"):
                continue
            with open(os.path.join(root, file), encoding="utf-8") as f:
                text = f.read()
            if not re.search(rf"\b{module}\b", text):
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.ImportFrom) and node.module == module:
                    used |= {alias.name for alias in node.names}
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == module:
                    used.add(node.attr)
    return used


def split_source(name, source, used_elsewhere=(), keep=(), first=()):
    """Returns {file name: source} for a module's always-loaded file and its parts, and the module."""
    module = Module(name, source, keep, first)
    # The always-loaded file and the parts only work with each other. Both carry this
    # number, so a part that an update has already replaced is refused, not run.
    with open(__file__, "rb") as f:
        build = int(hashlib.sha256(source.replace("\r\n", "\n").encode() + f.read().replace(b"\r\n", b"\n")).hexdigest()[:7], 16)
    parts = module.pack(build)
    files = {}
    resident, stand_ins = module.resident_source(parts, build, used_elsewhere)
    files[name + ".py"] = resident
    for i, names in enumerate(parts, 1):
        files[f"{name}_{i}.py"] = module.part_source(names, build)
    return files, parts, stand_ins


def split_build(folder):
    """Split the modules named in SPLIT, in a build folder that still has its .py files."""
    for file, options in SPLIT.items():
        path = os.path.join(folder, file)
        if not os.path.exists(path):
            continue
        name = file[:-3]
        with open(path, encoding="utf-8") as f:
            source = f.read()
        files, parts, stand_ins = split_source(name, source, names_used_elsewhere(folder, name), **options)
        print(f"{file}: {compiled_size(source)} bytes compiled")
        for new, text in files.items():
            if new != file and os.path.exists(os.path.join(folder, new)):
                raise SplitError(f"{new} already exists")
            with open(os.path.join(folder, new), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            number = new[len(name) + 1 : -3]
            holds = f"on demand: {', '.join(parts[int(number) - 1])}" if number else f"always loaded, with stand-ins for: {', '.join(stand_ins) or 'nothing'}"
            print(f"  {new}: {compiled_size(text)} bytes, {holds}")


def main():
    parser = argparse.ArgumentParser(description="Show how a module is split.")
    parser.add_argument("module", help="a module named in SPLIT, such as src/common/backend.py")
    parser.add_argument("folder", help="folder to write the result to")
    args = parser.parse_args()
    file = os.path.basename(args.module)
    if file not in SPLIT:
        sys.exit(f"{file} is not in SPLIT")
    os.makedirs(args.folder, exist_ok=True)
    with open(args.module, encoding="utf-8") as f:
        source = f.read()
    with open(os.path.join(args.folder, file), "w", encoding="utf-8") as f:
        f.write(source)
    split_build(args.folder)


if __name__ == "__main__":
    main()
