"""令和8年分（2026年〜）源泉徴収税額・支給額計算サービス。

国税庁「令和8年分 給与所得の源泉徴収税額表」および
「電子計算機等を使用して源泉徴収税額を計算する方法（財務省告示）」に準拠する。
"""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Literal

TaxCategory = Literal["monthly_ko", "monthly_otsu", "daily_hei"]


def calculate_gross_pay(hourly_wage: int, hours: float) -> int:
    """支給額（単価 × 時間数）を計算する。1円未満は四捨五入（50銭以上切上げ）。"""
    if hourly_wage <= 0 or hours <= 0:
        return 0
    amount = Decimal(hourly_wage) * Decimal(str(hours))
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _round_half_up_to_unit(value: Decimal, unit: int) -> int:
    """指定単位（10円・100円など）未満を四捨五入する。"""
    if value <= 0:
        return 0
    d_unit = Decimal(unit)
    return int((value / d_unit).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * d_unit)


def _employment_income_deduction_monthly(amount: Decimal) -> Decimal:
    """令和8年分 財務省告示 別表第一（給与所得控除の額・月額）。1円未満切上げ。"""
    if amount <= Decimal(158333):
        return Decimal(54167)
    if amount <= Decimal(299999):
        raw = amount * Decimal("0.30") + Decimal(6667)
    elif amount <= Decimal(549999):
        raw = amount * Decimal("0.20") + Decimal(36667)
    elif amount <= Decimal(708330):
        raw = amount * Decimal("0.10") + Decimal(91667)
    else:
        return Decimal(162500)
    return raw.to_integral_value(rounding=ROUND_CEILING)


def _basic_deduction_monthly(amount: Decimal) -> Decimal:
    """令和8年分 財務省告示 別表第三（基礎控除の額・月額）。"""
    if amount <= Decimal(2120833):
        return Decimal(48334)
    return Decimal(40000)


def _monthly_base_tax_ko_0(amount: Decimal) -> Decimal:
    """月額の課税給与所得に対する復興特別所得税込みの税額（扶養親族等0人基準）。"""
    if amount <= 0:
        return Decimal(0)
    deduction = _employment_income_deduction_monthly(amount) + _basic_deduction_monthly(amount)
    taxable = amount - deduction
    if taxable <= 0:
        return Decimal(0)
    if taxable <= Decimal(162500):
        base = taxable * Decimal("0.05")
    elif taxable <= Decimal(275000):
        base = taxable * Decimal("0.10") - Decimal(8125)
    elif taxable <= Decimal(579166):
        base = taxable * Decimal("0.20") - Decimal(35625)
    elif taxable <= Decimal(750000):
        base = taxable * Decimal("0.23") - Decimal(53000)
    elif taxable <= Decimal(1500000):
        base = taxable * Decimal("0.33") - Decimal(128000)
    elif taxable <= Decimal(3333333):
        base = taxable * Decimal("0.40") - Decimal(233000)
    else:
        base = taxable * Decimal("0.45") - Decimal(399667)
    return base * Decimal("1.021")


def _calc_monthly_ko(gross_pay: int) -> int:
    """月額表・甲欄（扶養親族等0人・令和8年分電算機計算の特例）。"""
    if gross_pay < 105000:
        return 0
    tax = _monthly_base_tax_ko_0(Decimal(gross_pay))
    return _round_half_up_to_unit(tax, 10)


def _annual_base_tax_before_surtax(annual_pay: Decimal) -> Decimal:
    """乙欄の 2.5倍 - 1.5倍 算式で用いる年額ベースの算出所得税額（復興税込前）。"""
    if annual_pay <= Decimal(1900000):
        koyo = Decimal(650000)
    elif annual_pay <= Decimal(3600000):
        koyo = annual_pay * Decimal("0.30") + Decimal(80000)
    elif annual_pay <= Decimal(6600000):
        koyo = annual_pay * Decimal("0.20") + Decimal(440000)
    elif annual_pay <= Decimal(8500000):
        koyo = annual_pay * Decimal("0.10") + Decimal(1100000)
    else:
        koyo = Decimal(1950000)

    taxable = annual_pay - koyo - Decimal(580000)
    if taxable <= 0:
        return Decimal(0)
    if taxable <= Decimal(1950000):
        return taxable * Decimal("0.05")
    if taxable <= Decimal(3300000):
        return taxable * Decimal("0.10") - Decimal(97500)
    if taxable <= Decimal(6950000):
        return taxable * Decimal("0.20") - Decimal(427500)
    if taxable <= Decimal(9000000):
        return taxable * Decimal("0.23") - Decimal(636000)
    if taxable <= Decimal(18000000):
        return taxable * Decimal("0.33") - Decimal(1536000)
    if taxable <= Decimal(40000000):
        return taxable * Decimal("0.40") - Decimal(2796000)
    return taxable * Decimal("0.45") - Decimal(4796000)


def _otsu_bracket_base(gross_pay: int) -> int:
    """月額表・乙欄（105,000円〜740,000円）の階差基準額を返す。"""
    if gross_pay < 221000:
        return 105000 + ((gross_pay - 105000) // 2000) * 2000
    if gross_pay < 440000:
        return 221000 + ((gross_pay - 221000) // 3000) * 3000
    if gross_pay < 560000:
        return 440000 + ((gross_pay - 440000) // 4000) * 4000
    return 560000 + ((gross_pay - 560000) // 5000) * 5000


def _calc_monthly_otsu(gross_pay: int) -> int:
    """月額表・乙欄（令和8年分）。"""
    if gross_pay <= 0:
        return 0
    if gross_pay < 105000:
        raw = Decimal(gross_pay) * Decimal("0.03063")
        return int(raw.to_integral_value(rounding=ROUND_FLOOR))
    if gross_pay <= 740000:
        base = Decimal(_otsu_bracket_base(gross_pay))
        a = _annual_base_tax_before_surtax(base * Decimal("2.5") * Decimal(12))
        b = _annual_base_tax_before_surtax(base * Decimal("1.5") * Decimal(12))
        c = ((a - b) / Decimal(12)) * Decimal("1.021")
        return _round_half_up_to_unit(c, 100)
    if gross_pay < 1710000:
        raw = Decimal(259200) + Decimal(gross_pay - 740000) * Decimal("0.4084")
        return int(raw.to_integral_value(rounding=ROUND_FLOOR))
    raw = Decimal(655400) + Decimal(gross_pay - 1710000) * Decimal("0.45945")
    return int(raw.to_integral_value(rounding=ROUND_FLOOR))


def _calc_daily_hei_single(daily_gross: int) -> int:
    """日額表・丙欄の1日あたりの源泉所得税額（令和8年分）。"""
    if daily_gross < 9800:
        return 0
    # 100円単位の階級中央値に対して年264日換算（扶養3人相当）で算出
    bracket_low = (daily_gross // 100) * 100
    if bracket_low < 9900:
        return 0
    ann = Decimal(bracket_low + 50) * Decimal(264)
    if ann <= Decimal(1900000):
        koyo = Decimal(650000)
    elif ann <= Decimal(3600000):
        koyo = ann * Decimal("0.30") + Decimal(80000)
    elif ann <= Decimal(6600000):
        koyo = ann * Decimal("0.20") + Decimal(440000)
    elif ann <= Decimal(8500000):
        koyo = ann * Decimal("0.10") + Decimal(1100000)
    else:
        koyo = Decimal(1950000)

    taxable = ann - koyo - Decimal(1735000)
    if taxable <= 0:
        return 0
    if taxable <= Decimal(1950000):
        base = taxable * Decimal("0.05")
    elif taxable <= Decimal(3300000):
        base = taxable * Decimal("0.10") - Decimal(97500)
    elif taxable <= Decimal(6950000):
        base = taxable * Decimal("0.20") - Decimal(427500)
    elif taxable <= Decimal(9000000):
        base = taxable * Decimal("0.23") - Decimal(636000)
    elif taxable <= Decimal(18000000):
        base = taxable * Decimal("0.33") - Decimal(1536000)
    elif taxable <= Decimal(40000000):
        base = taxable * Decimal("0.40") - Decimal(2796000)
    else:
        base = taxable * Decimal("0.45") - Decimal(4796000)

    daily_tax = (base * Decimal("1.021")) / Decimal(264)
    return int(daily_tax.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def calculate_withholding_tax(
    gross_pay: int,
    tax_category: TaxCategory,
    daily_gross_amounts: list[int] | None = None,
) -> int:
    """税区分に応じた源泉所得税額を計算する。"""
    if gross_pay <= 0:
        return 0
    if tax_category == "monthly_ko":
        return _calc_monthly_ko(gross_pay)
    if tax_category == "monthly_otsu":
        return _calc_monthly_otsu(gross_pay)
    if tax_category == "daily_hei":
        amounts = daily_gross_amounts if daily_gross_amounts is not None else [gross_pay]
        return sum(_calc_daily_hei_single(a) for a in amounts if a > 0)
    return 0


def calculate_net_pay(gross_pay: int, withholding_tax: int) -> int:
    """差引支給額（支給額 - 源泉所得税額）を計算する。"""
    return max(0, gross_pay - max(0, withholding_tax))
