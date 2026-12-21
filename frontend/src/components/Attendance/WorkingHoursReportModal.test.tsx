import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { WorkingHoursReportModal } from './WorkingHoursReportModal';
import { fetchWorkingHoursReport } from '../../api/working_hours_report';
import type { WorkingHoursReportResponse } from '../../types/working_hours_report';

vi.mock('../../api/working_hours_report', () => ({
  fetchWorkingHoursReport: vi.fn(),
}));

const baseReport: WorkingHoursReportResponse = {
  year: 2026,
  month: 7,
  year_month: '2026-07',
  title: '2026年 7月分 教学系予算パートタイム職員等勤務時間報告書',
  user: {
    user_id: 'emp-1',
    full_name: '山田 太郎',
    name_kana: 'ヤマダ タロウ',
    department: '研究開発部',
    worker_id: 'EMP-001',
  },
  days: [
    {
      date: '2026-07-01',
      day_of_week_label: '1(水)',
      is_weekend: false,
      start_time: '13:00',
      end_time: '18:00',
      break_time_str: null,
      actual_work_time_str: '5:00',
      requested_work_hours: 5.0,
      work_content: '青学つくまなラボ 利用者対応',
      remarks: null,
    },
  ],
  total_actual_work_time_str: '(5:00)',
  total_requested_work_hours: 10.0,
  accounting: {
    hourly_wage: 1280,
    hours: 10.0,
    gross_pay: 12800,
    tax_category: 'monthly_ko',
    withholding_tax: 0,
    net_pay: 12800,
    commuting_allowance: 500,
    working_days: 2,
    commuting_allowance_total: 1000,
    overtime_warning_dates: [],
  },
};

describe('WorkingHoursReportModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('経理課使用欄の初期値表示・単価編集・税区分切替が連動し、源泉所得税額は自動計算専用である', async () => {
    vi.mocked(fetchWorkingHoursReport).mockResolvedValueOnce(baseReport);

    render(<WorkingHoursReportModal token="tok" yearMonth="2026-07" userId="emp-1" onClose={vi.fn()} />);

    const wageInput = await screen.findByLabelText('単価');
    expect(screen.getByText('支給金額の計算')).toBeInTheDocument();
    expect(screen.getByText('通勤手当')).toBeInTheDocument();
    expect((wageInput as HTMLInputElement).value).toBe('1280');
    expect(screen.getByTestId('accounting-hours').textContent).toBe('10.0');
    expect(screen.getByTestId('accounting-gross-pay').textContent).toBe('12,800');
    expect(screen.getByTestId('accounting-withholding-tax').textContent).toBe('0');
    expect(screen.getByTestId('accounting-net-pay').textContent).toBe('12,800');
    expect(screen.getByRole('button', { name: '月甲' }).getAttribute('aria-pressed')).toBe('true');

    // 源泉所得税額の入力欄は存在しない
    expect(screen.queryByLabelText('源泉所得税額')).toBeNull();

    // 単価を変更すると支給額・差引支給額が再計算される
    fireEvent.change(wageInput, { target: { value: '1500' } });
    expect(screen.getByTestId('accounting-gross-pay').textContent).toBe('15,000');
    expect(screen.getByTestId('accounting-withholding-tax').textContent).toBe('0');
    expect(screen.getByTestId('accounting-net-pay').textContent).toBe('15,000');

    // 税区分を「月乙」に切り替えると税額が自動再計算される (15000 * 0.03063 = 459円)
    fireEvent.click(screen.getByRole('button', { name: '月乙' }));
    expect(screen.getByRole('button', { name: '月乙' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByTestId('accounting-withholding-tax').textContent).toBe('459');
    expect(screen.getByTestId('accounting-net-pay').textContent).toBe('14,541');

    // 執行依頼書№が入力できる
    const reqNoInput = screen.getByLabelText('執行依頼書№') as HTMLInputElement;
    fireEvent.change(reqNoInput, { target: { value: 'REQ-2026-001' } });
    expect(reqNoInput.value).toBe('REQ-2026-001');

    // 通勤手当の初期表示と一時編集（支給額・税額・差引支給額には影響しない）
    const commutingInput = screen.getByLabelText('通勤手当') as HTMLInputElement;
    expect(commutingInput.value).toBe('500');
    expect(screen.getByTestId('accounting-working-days').textContent).toBe('2');
    expect(screen.getByTestId('accounting-commuting-total').textContent).toBe('1,000');

    fireEvent.change(commutingInput, { target: { value: '800' } });
    expect(screen.getByTestId('accounting-commuting-total').textContent).toBe('1,600');
    expect(screen.getByTestId('accounting-gross-pay').textContent).toBe('15,000');
    expect(screen.getByTestId('accounting-withholding-tax').textContent).toBe('459');
    expect(screen.getByTestId('accounting-net-pay').textContent).toBe('14,541');
  });

  it('1日実働7時間超の日がある場合に警告バナーを表示する', async () => {
    vi.mocked(fetchWorkingHoursReport).mockResolvedValueOnce({
      ...baseReport,
      accounting: {
        ...baseReport.accounting,
        overtime_warning_dates: ['2(木) (7:30)'],
      },
    });

    render(<WorkingHoursReportModal token="tok" yearMonth="2026-07" userId="emp-1" onClose={vi.fn()} />);

    await waitFor(() => {
      const alert = screen.getByRole('alert');
      expect(alert.textContent).toContain('2(木) (7:30)');
      expect(alert.textContent).toContain('経理課へご連絡ください');
    });
  });
});
