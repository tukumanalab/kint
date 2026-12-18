import type { TaxCategory } from '../types/user';

/**
 * 支給額（単価 × 時間数）を計算する。1円未満は四捨五入（50銭以上切上げ）。
 */
export function calculateGrossPay(hourlyWage: number, hours: number): number {
  if (!Number.isFinite(hourlyWage) || !Number.isFinite(hours) || hourlyWage <= 0 || hours <= 0) {
    return 0;
  }
  const scaledHours = Math.round(hours * 10000);
  return Math.floor((hourlyWage * scaledHours + 5000) / 10000);
}

function roundHalfUpToUnit(value: number, unit: number): number {
  if (value <= 0) return 0;
  return Math.round(value / unit) * unit;
}

function employmentIncomeDeductionMonthly(amount: number): number {
  if (amount <= 158333) return 54167;
  if (amount <= 299999) return Math.ceil((amount * 30) / 100 + 6667 - 1e-9);
  if (amount <= 549999) return Math.ceil((amount * 20) / 100 + 36667 - 1e-9);
  if (amount <= 708330) return Math.ceil((amount * 10) / 100 + 91667 - 1e-9);
  return 162500;
}

function basicDeductionMonthly(amount: number): number {
  return amount <= 2120833 ? 48334 : 40000;
}

function monthlyBaseTaxKo0(amount: number): number {
  if (amount <= 0) return 0;
  const deduction = employmentIncomeDeductionMonthly(amount) + basicDeductionMonthly(amount);
  const taxable = amount - deduction;
  if (taxable <= 0) return 0;
  let base: number;
  if (taxable <= 162500) {
    base = taxable * 0.05;
  } else if (taxable <= 275000) {
    base = taxable * 0.1 - 8125;
  } else if (taxable <= 579166) {
    base = taxable * 0.2 - 35625;
  } else if (taxable <= 750000) {
    base = taxable * 0.23 - 53000;
  } else if (taxable <= 1500000) {
    base = taxable * 0.33 - 128000;
  } else if (taxable <= 3333333) {
    base = taxable * 0.4 - 233000;
  } else {
    base = taxable * 0.45 - 399667;
  }
  return (base * 1021) / 1000;
}

function calcMonthlyKo(grossPay: number): number {
  if (grossPay < 105000) return 0;
  return roundHalfUpToUnit(monthlyBaseTaxKo0(grossPay), 10);
}

function annualBaseTaxBeforeSurtax(annualPay: number): number {
  let koyo: number;
  if (annualPay <= 1900000) {
    koyo = 650000;
  } else if (annualPay <= 3600000) {
    koyo = annualPay * 0.3 + 80000;
  } else if (annualPay <= 6600000) {
    koyo = annualPay * 0.2 + 440000;
  } else if (annualPay <= 8500000) {
    koyo = annualPay * 0.1 + 1100000;
  } else {
    koyo = 1950000;
  }
  const taxable = annualPay - koyo - 580000;
  if (taxable <= 0) return 0;
  if (taxable <= 1950000) return taxable * 0.05;
  if (taxable <= 3300000) return taxable * 0.1 - 97500;
  if (taxable <= 6950000) return taxable * 0.2 - 427500;
  if (taxable <= 9000000) return taxable * 0.23 - 636000;
  if (taxable <= 18000000) return taxable * 0.33 - 1536000;
  if (taxable <= 40000000) return taxable * 0.4 - 2796000;
  return taxable * 0.45 - 4796000;
}

function otsuBracketBase(grossPay: number): number {
  if (grossPay < 221000) {
    return 105000 + Math.floor((grossPay - 105000) / 2000) * 2000;
  }
  if (grossPay < 440000) {
    return 221000 + Math.floor((grossPay - 221000) / 3000) * 3000;
  }
  if (grossPay < 560000) {
    return 440000 + Math.floor((grossPay - 440000) / 4000) * 4000;
  }
  return 560000 + Math.floor((grossPay - 560000) / 5000) * 5000;
}

function calcMonthlyOtsu(grossPay: number): number {
  if (grossPay <= 0) return 0;
  if (grossPay < 105000) {
    return Math.floor((grossPay * 3063) / 100000);
  }
  if (grossPay <= 740000) {
    const base = otsuBracketBase(grossPay);
    const a = annualBaseTaxBeforeSurtax(base * 2.5 * 12);
    const b = annualBaseTaxBeforeSurtax(base * 1.5 * 12);
    const c = (((a - b) / 12) * 1021) / 1000;
    return roundHalfUpToUnit(c, 100);
  }
  if (grossPay < 1710000) {
    return Math.floor(259200 + ((grossPay - 740000) * 4084) / 10000);
  }
  return Math.floor(655400 + ((grossPay - 1710000) * 45945) / 100000);
}

function calcDailyHeiSingle(dailyGross: number): number {
  if (dailyGross < 9800) return 0;
  const bracketLow = Math.floor(dailyGross / 100) * 100;
  if (bracketLow < 9900) return 0;
  const ann = (bracketLow + 50) * 264;
  let koyo: number;
  if (ann <= 1900000) {
    koyo = 650000;
  } else if (ann <= 3600000) {
    koyo = ann * 0.3 + 80000;
  } else if (ann <= 6600000) {
    koyo = ann * 0.2 + 440000;
  } else if (ann <= 8500000) {
    koyo = ann * 0.1 + 1100000;
  } else {
    koyo = 1950000;
  }
  const taxable = ann - koyo - 1735000;
  if (taxable <= 0) return 0;
  let base: number;
  if (taxable <= 1950000) {
    base = taxable * 0.05;
  } else if (taxable <= 3300000) {
    base = taxable * 0.1 - 97500;
  } else if (taxable <= 6950000) {
    base = taxable * 0.2 - 427500;
  } else if (taxable <= 9000000) {
    base = taxable * 0.23 - 636000;
  } else if (taxable <= 18000000) {
    base = taxable * 0.33 - 1536000;
  } else if (taxable <= 40000000) {
    base = taxable * 0.4 - 2796000;
  } else {
    base = taxable * 0.45 - 4796000;
  }
  const dailyTax = (base * 1021) / (1000 * 264);
  return Math.round(dailyTax);
}

/**
 * 令和8年分（2026年〜）源泉徴収税額表に基づく源泉所得税額を計算する。
 */
export function calculateWithholdingTax(
  grossPay: number,
  taxCategory: TaxCategory,
  dailyGrossAmounts?: number[],
): number {
  if (grossPay <= 0) return 0;
  if (taxCategory === 'monthly_ko') {
    return calcMonthlyKo(grossPay);
  }
  if (taxCategory === 'monthly_otsu') {
    return calcMonthlyOtsu(grossPay);
  }
  if (taxCategory === 'daily_hei') {
    const amounts = dailyGrossAmounts ?? [grossPay];
    return amounts.reduce((sum, a) => sum + (a > 0 ? calcDailyHeiSingle(a) : 0), 0);
  }
  return 0;
}

/**
 * 差引支給額（支給額 - 源泉所得税額）を計算する。
 */
export function calculateNetPay(grossPay: number, withholdingTax: number): number {
  return Math.max(0, grossPay - Math.max(0, withholdingTax));
}
