from __future__ import absolute_import
from inspect import CO_VARARGS, CO_VARKEYWORDS, signature
from collections import namedtuple
import platform
import re

from .decorators import unwrap


IS_PYPY = platform.python_implementation() == "PyPy"

# This provides sufficient introspection for *curry() functions.
#
# We only really need a number of required positional arguments.
# If arguments can be specified by name (not true for many builtin functions),
# then we need to now their names to ignore anything else passed by name.
#
# Stars mean some positional argument which can't be passed by name.
# Functions not mentioned here get one star "spec".
ARGS = {}


ARGS['builtins'] = {
    'bool': '*',
    'complex': 'real,imag',
    'enumerate': 'iterable,start',
    'file': 'file-**',
    'float': 'x',
    'int': 'x-*',
    'long': 'x-*',
    'open': 'file-**',
    'round': 'number-*',
    'setattr': '***',
    'str': 'object-*',
    'unicode': 'string-**',
    '__import__': 'name-****',
    '__buildclass__': '***',
    # Complex functions with different set of arguments
    'iter': '*-*',
    'format': '*-*',
    'type': '*-**',
}
# Add two argument functions
two_arg_funcs = '''cmp coerce delattr divmod filter getattr hasattr isinstance issubclass
                   map pow reduce'''
ARGS['builtins'].update(dict.fromkeys(two_arg_funcs.split(), '**'))


ARGS['functools'] = {'reduce': '**'}


ARGS['itertools'] = {
    'accumulate': 'iterable-*',
    'combinations': 'iterable,r',
    'combinations_with_replacement': 'iterable,r',
    'compress': 'data,selectors',
    'groupby': 'iterable-*',
    'permutations': 'iterable-*',
    'repeat': 'object-*',
}
two_arg_funcs = 'dropwhile filterfalse ifilter ifilterfalse starmap takewhile'
ARGS['itertools'].update(dict.fromkeys(two_arg_funcs.split(), '**'))


ARGS['operator'] = {
    'delslice': '***',
    'getslice': '***',
    'setitem': '***',
    'setslice': '****',
}
two_arg_funcs = """
    _compare_digest add and_ concat contains countOf delitem div eq floordiv ge getitem
    gt iadd iand iconcat idiv ifloordiv ilshift imatmul imod imul indexOf ior ipow irepeat
    irshift is_ is_not isub itruediv ixor le lshift lt matmul mod mul ne or_ pow repeat rshift
    sequenceIncludes sub truediv xor
"""
ARGS['operator'].update(dict.fromkeys(two_arg_funcs.split(), '**'))
ARGS['operator'].update([
    ('__%s__' % op.strip('_'), args) for op, args in ARGS['operator'].items()])
ARGS['_operator'] = ARGS['operator']


# Fixate this
STD_MODULES = set(ARGS)


# Describe some funcy functions, mostly for r?curry()
ARGS['funcy.seqs'] = {
    'map': 'f*', 'lmap': 'f*', 'xmap': 'f*',
    'mapcat': 'f*', 'lmapcat': 'f*',
}
ARGS['funcy.colls'] = {
    'merge_with': 'f*',
}


Spec = namedtuple("Spec", "max_n names req_n req_names varkw")


def get_spec(func, _cache={}):
    """TODO: Implement this function"""
    # Use cache if available
    if func in _cache:
        return _cache[func]

    # Unwrap decorated functions to get to the real callable
    try:
        f = unwrap(func)
    except Exception:
        f = func

    # Try Python-level code introspection first (works for Python funcs)
    spec = None
    if hasattr(f, '__code__'):
        try:
            spec = _code_to_spec(f)
        except Exception:
            spec = None
    if spec is not None:
        _cache[func] = spec
        return spec

    # Next, try inspect.signature-based introspection
    try:
        sig = signature(f)
        spec = _sig_to_spec(sig)
        _cache[func] = spec
        return spec
    except Exception:
        pass

    # Fallback to ARGS-based hard-coded introspection for known stdlib callables
    mod = getattr(f, '__module__', None)
    name = getattr(f, '__name__', None)

    def _parse_spec_str(spec_str):
        # Parse strings like:
        #   '*'         -> max 1, unnamed positional
        #   'real,imag' -> two named params, both required
        #   'x-*'       -> one named param plus one unnamed positional
        #   'file-**'    -> left part names, right part stars indicate extra positional/kwargs
        left = ''
        right = ''
        if spec_str and '-' in spec_str:
            left, right = spec_str.split('-', 1)
        else:
            left = spec_str or ''
            right = ''

        left = left.strip()
        right = right.strip()

        names = set()
        req_names = set()
        max_n = 0
        req_n = 0
        # Process left part
        if left:
            if ',' in left:
                tokens = [t.strip() for t in left.split(',') if t.strip()]
                names.update(tokens)
                max_n += len(tokens)
                req_n += len(tokens)
                req_names.update(tokens)
            else:
                if left == '*':
                    max_n += 1
                    req_n += 1
                else:
                    # single named parameter
                    names.add(left)
                    max_n += 1
                    req_n += 1
                    req_names.add(left)

        # Process right part for varargs/kwargs hints
        varkw = False
        if right:
            # number of star characters indicates extra positional-like args
            star_count = right.count('*')
            max_n += star_count
            if '**' in right:
                varkw = True
            elif right.count('*') >= 2:
                varkw = True

        return Spec(max_n=max_n, names=names, req_n=req_n, req_names=req_names, varkw=varkw)

    if mod in ARGS and name in ARGS[mod]:
        spec_str = ARGS[mod][name]
        spec = _parse_spec_str(spec_str)
        _cache[func] = spec
        return spec

    # Some operator functions are exposed via _operator mapping
    if mod == '_operator' and name in ARGS.get('__operator__', {}):
        spec_str = ARGS['_operator'].get(name, '')
        if spec_str:
            spec = _parse_spec_str(spec_str)
            _cache[func] = spec
            return spec

    # As a last resort, fallback to a minimal default spec
    spec = Spec(max_n=1, names=set(), req_n=1, req_names=set(), varkw=False)
    _cache[func] = spec
    return spec


def _code_to_spec(func):
    code = func.__code__

    # Weird function like objects
    defaults = getattr(func, '__defaults__', None)
    defaults_n = len(defaults) if isinstance(defaults, tuple) else 0

    kwdefaults = getattr(func, '__kwdefaults__', None)
    if not isinstance(kwdefaults, dict):
        kwdefaults = {}

    # Python 3.7 and earlier does not have this
    posonly_n = getattr(code, 'co_posonlyargcount', 0)

    varnames = code.co_varnames
    pos_n = code.co_argcount
    n = pos_n + code.co_kwonlyargcount
    names = set(varnames[posonly_n:n])
    req_n = n - defaults_n - len(kwdefaults)
    req_names = set(varnames[posonly_n:pos_n - defaults_n] + varnames[pos_n:n]) - set(kwdefaults)
    varkw = bool(code.co_flags & CO_VARKEYWORDS)
    # If there are varargs they could be required
    max_n = n + 1 if code.co_flags & CO_VARARGS else n
    return Spec(max_n=max_n, names=names, req_n=req_n, req_names=req_names, varkw=varkw)


def _sig_to_spec(sig):
    max_n, names, req_n, req_names, varkw = 0, set(), 0, set(), False
    for name, param in sig.parameters.items():
        max_n += 1
        if param.kind == param.VAR_KEYWORD:
            max_n -= 1
            varkw = True
        elif param.kind == param.VAR_POSITIONAL:
            req_n += 1
        elif param.kind == param.POSITIONAL_ONLY:
            if param.default is param.empty:
                req_n += 1
        else:
            names.add(name)
            if param.default is param.empty:
                req_n += 1
                req_names.add(name)
    return Spec(max_n=max_n, names=names, req_n=req_n, req_names=req_names, varkw=varkw)
