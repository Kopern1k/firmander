"""Bounded, decimal-only arithmetic for interactive invoice unit prices.

Input formulas are conveniences in the CLI, never executable source code.
The draft stores only the validated numerical price, not the expression.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation, ROUND_HALF_UP, localcontext
import re

from .invoice_models import decimal_text

_FOUR_PLACES = Decimal('0.0001')
_MAX_PRICE = Decimal('999999999.9999')
_PERCENT = re.compile(r'(?<![\w.])((?:\d+(?:\.\d+)?|\.\d+))\s*%')
_LITERAL = re.compile(r'(?:\d+(?:\.\d+)?|\.\d+)')
_ALLOWED_EXPRESSION = re.compile(r'[\d\s.+\-*/(),%A-Za-z_]+')


@dataclass(frozen=True)
class PriceResult:
    value: str
    formula: bool
    rounded: bool = False


def _compute(source: str) -> Decimal:
    try:
        tree = ast.parse(source, mode='eval')
    except (SyntaxError, ValueError) as exc:
        raise ValueError('Invalid price formula') from exc

    if sum(1 for _ in ast.walk(tree)) > 50:
        raise ValueError('Price formula is too complex')

    def visit(node: ast.AST, depth: int = 0) -> Decimal:
        if depth > 16:
            raise ValueError('Price formula is too deeply nested')
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            literal = ast.get_source_segment(source, node)
            if literal is None or not _LITERAL.fullmatch(literal) or len(literal) > 35:
                raise ValueError('Use ordinary decimal numbers in formulas')
            return Decimal(literal)
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            number = visit(node.operand, depth + 1)
            return number if isinstance(node.op, ast.UAdd) else -number
        if isinstance(node, ast.BinOp):
            if type(node.op) not in (ast.Add, ast.Sub, ast.Mult, ast.Div):
                raise ValueError('Only +, -, *, /, percentages and round() are supported')
            left = visit(node.left, depth + 1)
            right = visit(node.right, depth + 1)
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            else:
                if right == 0:
                    raise ValueError('Division by zero in price formula')
                result = left / right
            if not result.is_finite() or abs(result) > Decimal('1e15'):
                raise ValueError('Price formula result is too large')
            return result
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'round':
            if node.keywords or len(node.args) != 2:
                raise ValueError('Use round(expression, decimal_places), where places is 0–4')
            ndigits = node.args[1]
            if not isinstance(ndigits, ast.Constant) or type(ndigits.value) is not int or not 0 <= ndigits.value <= 4:
                raise ValueError('round() decimal_places must be an integer from 0 to 4')
            amount = visit(node.args[0], depth + 1)
            return amount.quantize(Decimal(1).scaleb(-ndigits.value), rounding=ROUND_HALF_UP)
        raise ValueError('Unsupported formula element (functions other than round are not allowed)')

    with localcontext() as ctx:
        ctx.prec = 34
        try:
            result = visit(tree.body)
        except (InvalidOperation, DivisionByZero, OverflowError) as exc:
            raise ValueError('Cannot calculate price formula') from exc
    return result


def price_from_input(text: str) -> PriceResult:
    """Parse a literal or a safe formula and return a 4-decimal-compatible value.

    Bare calculations and '=...' are accepted. The postfix '%' applies to a
    numeric literal, e.g. 0.5% = 0.005, not to the whole left-hand expression.
    Result is rounded HALF_UP to at most four fractional places if needed.
    """
    source = text.strip()
    if not source:
        raise ValueError('Price cannot be empty')
    if not source.startswith('='):
        try:
            return PriceResult(decimal_text(source, 'unit_price'), formula=False)
        except ValueError:
            pass
    formula = source[1:].strip() if source.startswith('=') else source
    if not formula or len(formula) > 160:
        raise ValueError('Price formula must contain 1–160 characters')
    if not _ALLOWED_EXPRESSION.fullmatch(formula):
        raise ValueError('Invalid characters in price formula')
    normalized = _PERCENT.sub(lambda match: f'({match.group(1)}/100)', formula)
    if '%' in normalized:
        raise ValueError('Percentages must follow a number, e.g. 0.5%')
    value = _compute(normalized)
    if not value.is_finite() or value < 0 or value > _MAX_PRICE:
        raise ValueError('Unit price must be between 0 and 999999999.9999 EUR')
    rounded_value = value.quantize(_FOUR_PLACES, rounding=ROUND_HALF_UP)
    rounded = value != rounded_value
    # Return a canonical literal that the invoice schema will accept.
    result = decimal_text(format(rounded_value.normalize(), 'f'), 'unit_price')
    return PriceResult(result, formula=True, rounded=rounded)
