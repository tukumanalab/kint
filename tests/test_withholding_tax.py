"""令和8年分 源泉徴収税額・支給額計算のユニットテスト。"""

from kint.services.withholding_tax import (
    calculate_gross_pay,
    calculate_net_pay,
    calculate_withholding_tax,
)


def test_calculate_gross_pay_rounding() -> None:
    """単価×時間数の計算と1円未満四捨五入（50銭以上切上げ）を検証する。"""
    assert calculate_gross_pay(1280, 16.5) == 21120
    assert calculate_gross_pay(1281, 0.5) == 641  # 640.5 -> 641
    assert calculate_gross_pay(1280, 0.0) == 0
    assert calculate_gross_pay(0, 10.0) == 0


def test_withholding_tax_monthly_ko() -> None:
    """月額表・甲欄（扶養0人・令和8年分）の税額計算を検証する。"""
    assert calculate_withholding_tax(0, "monthly_ko") == 0
    assert calculate_withholding_tax(104999, "monthly_ko") == 0
    assert calculate_withholding_tax(106000, "monthly_ko") == 180
    assert calculate_withholding_tax(108000, "monthly_ko") == 280
    assert calculate_withholding_tax(110000, "monthly_ko") == 380
    assert calculate_withholding_tax(112000, "monthly_ko") == 480
    assert calculate_withholding_tax(158000, "monthly_ko") == 2830
    assert calculate_withholding_tax(200000, "monthly_ko") == 4340
    assert calculate_withholding_tax(300500, "monthly_ko") == 7930


def test_withholding_tax_monthly_otsu() -> None:
    """月額表・乙欄（令和8年分）の税額計算を検証する。"""
    assert calculate_withholding_tax(0, "monthly_otsu") == 0
    # 105,000円未満: 3.063%（1円未満切捨て）
    assert calculate_withholding_tax(21120, "monthly_otsu") == 646  # 21120 * 0.03063 = 646.9056
    assert calculate_withholding_tax(100000, "monthly_otsu") == 3063
    # 105,000円〜740,000円: 階差基準値に基づく乙欄算式
    assert calculate_withholding_tax(105000, "monthly_otsu") == 3800
    assert calculate_withholding_tax(107000, "monthly_otsu") == 3800
    assert calculate_withholding_tax(109000, "monthly_otsu") == 3900
    assert calculate_withholding_tax(111000, "monthly_otsu") == 4000
    assert calculate_withholding_tax(157000, "monthly_otsu") == 9500
    assert calculate_withholding_tax(199000, "monthly_otsu") == 19700
    assert calculate_withholding_tax(251000, "monthly_otsu") == 36600
    assert calculate_withholding_tax(299000, "monthly_otsu") == 53600
    # 740,000円超
    assert calculate_withholding_tax(800000, "monthly_otsu") == 283704


def test_withholding_tax_daily_hei() -> None:
    """日額表・丙欄（令和8年分）の日額合算を検証する。"""
    # 1日 9,800円未満は0円（例: 時給1280円 × 7時間 = 8,960円）
    assert calculate_withholding_tax(
        17920, "daily_hei", daily_gross_amounts=[8960, 8960]
    ) == 0
    # 9,800円以上は日額ごとに課税して合算
    assert calculate_withholding_tax(
        30000, "daily_hei", daily_gross_amounts=[15000, 15000]
    ) == 388  # 194 * 2
    assert calculate_withholding_tax(20000, "daily_hei", daily_gross_amounts=[20000]) == 419


def test_calculate_net_pay() -> None:
    """差引支給額の計算と負数防止を検証する。"""
    assert calculate_net_pay(21120, 0) == 21120
    assert calculate_net_pay(108000, 280) == 107720
    assert calculate_net_pay(1000, 5000) == 0
