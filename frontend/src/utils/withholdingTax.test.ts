import { describe, expect, it } from 'vitest';
import {
  calculateGrossPay,
  calculateNetPay,
  calculateWithholdingTax,
} from './withholdingTax';

describe('withholdingTax', () => {
  it('単価×時間数の計算と四捨五入を行う', () => {
    expect(calculateGrossPay(1280, 16.5)).toBe(21120);
    expect(calculateGrossPay(1281, 0.5)).toBe(641);
    expect(calculateGrossPay(1280, 0)).toBe(0);
    expect(calculateGrossPay(0, 10)).toBe(0);
  });

  it('月甲（扶養0人・令和8年分）の源泉所得税を計算する', () => {
    expect(calculateWithholdingTax(104999, 'monthly_ko')).toBe(0);
    expect(calculateWithholdingTax(106000, 'monthly_ko')).toBe(180);
    expect(calculateWithholdingTax(108000, 'monthly_ko')).toBe(280);
    expect(calculateWithholdingTax(158000, 'monthly_ko')).toBe(2830);
    expect(calculateWithholdingTax(200000, 'monthly_ko')).toBe(4340);
    expect(calculateWithholdingTax(300500, 'monthly_ko')).toBe(7930);
  });

  it('月乙（令和8年分）の源泉所得税を計算する', () => {
    expect(calculateWithholdingTax(21120, 'monthly_otsu')).toBe(646);
    expect(calculateWithholdingTax(100000, 'monthly_otsu')).toBe(3063);
    expect(calculateWithholdingTax(105000, 'monthly_otsu')).toBe(3800);
    expect(calculateWithholdingTax(157000, 'monthly_otsu')).toBe(9500);
    expect(calculateWithholdingTax(251000, 'monthly_otsu')).toBe(36600);
    expect(calculateWithholdingTax(800000, 'monthly_otsu')).toBe(283704);
  });

  it('日丙（令和8年分）の日額合算を行う', () => {
    expect(calculateWithholdingTax(17920, 'daily_hei', [8960, 8960])).toBe(0);
    expect(calculateWithholdingTax(30000, 'daily_hei', [15000, 15000])).toBe(388);
    expect(calculateWithholdingTax(20000, 'daily_hei', [20000])).toBe(419);
  });

  it('差引支給額を計算する', () => {
    expect(calculateNetPay(108000, 280)).toBe(107720);
    expect(calculateNetPay(1000, 5000)).toBe(0);
  });
});
