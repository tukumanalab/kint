import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { AttendancePage } from './AttendancePage';
import * as attendanceApi from '../../api/attendance';
import type { UseAuth } from '../../hooks/useAuth';

vi.mock('../../api/attendance', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/attendance')>();
  return {
    ...actual,
    getAttendanceSummary: vi.fn(),
    getMonthlyAttendanceDetail: vi.fn(),
    listCorrectionRequests: vi.fn(),
    getAttendanceHistory: vi.fn(),
    getMonthlyComment: vi.fn(),
    saveMonthlyComment: vi.fn(),
  };
});

vi.mock('../../api/docs', () => ({
  fetchAttendanceGuide: vi.fn().mockResolvedValue({
    title: '勤怠管理画面 使い方ガイド',
    content: '# 勤怠管理画面 使い方ガイド\n\n## 1. 勤怠記録の修正方法\n\n勤怠の修正申請や直接修正が可能です。\n',
  }),
}));

vi.mock('../../api/working_hours_report', () => ({
  fetchWorkingHoursReport: vi.fn().mockResolvedValue({
    year: 2026,
    month: 7,
    year_month: '2026-07',
    title: '教学系予算パートタイム職員等勤務時間報告書',
    user: {
      user_id: 'employee-user',
      full_name: '従業員花子',
      name_kana: 'ジュウギョウインハナコ',
      department: 'テスト所属',
      worker_id: 'W12345',
    },
    days: [],
    total_actual_work_time_str: '(0:00)',
    total_requested_work_hours: 0,
    accounting: {
      hourly_wage: 1280,
      hours: 0,
      gross_pay: 0,
      tax_category: 'monthly_ko',
      withholding_tax: 0,
      net_pay: 0,
      commuting_allowance: 0,
      working_days: 0,
      commuting_allowance_total: 0,
      overtime_warning_dates: [],
    },
  }),
}));

const mockAdminUser = {
  id: 'admin-user',
  name: 'admin',
  full_name: '管理者太郎',
  email: 'admin@example.com',
  role: 'admin' as const,
};

const mockEmployeeUser = {
  id: 'employee-user',
  name: 'employee',
  full_name: '従業員花子',
  email: 'employee@example.com',
  role: 'employee' as const,
};

function makeAuth(user: typeof mockAdminUser | typeof mockEmployeeUser): UseAuth {
  return {
    token: 'test-token',
    user,
    isLoading: false,
    error: null,
    pendingIdToken: null,
    loginWithGoogle: vi.fn(),
    register: vi.fn(),
    cancelRegister: vi.fn(),
    logout: vi.fn(),
  };
}

const mockSummaries = [
  {
    user_id: 'employee-user',
    user_name: 'employee',
    full_name: '従業員花子',
    email: 'employee@example.com',
    prescribed_days: 20,
    working_days: 18,
    total_working_hours: 144,
    total_requested_hours: 144,
    total_overtime_hours: 10,
    late_count: 1,
    early_leave_count: 0,
    absence_days: 2,
    incomplete_days: 0,
    alert_count: 0,
    unacknowledged_alert_count: 0,
    yearly_working_hours: 144,
  },
  {
    user_id: 'no-work-user',
    user_name: 'noworker',
    full_name: '未勤務太郎',
    email: 'nowork@example.com',
    prescribed_days: 10,
    working_days: 0,
    total_working_hours: 0,
    total_requested_hours: 0,
    total_overtime_hours: 0,
    late_count: 0,
    early_leave_count: 0,
    absence_days: 0,
    incomplete_days: 0,
    alert_count: 0,
    unacknowledged_alert_count: 0,
    yearly_working_hours: 0,
  },
];

const mockDetail = {
  user_id: 'employee-user',
  year_month: '2026-06',
  summary: mockSummaries[0],
  days: [
    {
      work_date: '2026-06-09',
      attendance_id: 'att-123',
      has_shift: true,
      is_holiday: false,
      shift_start: '2026-06-09T09:00:00Z',
      shift_end: '2026-06-09T18:00:00Z',
      check_in: '2026-06-09T09:00:00Z',
      check_out: '2026-06-09T18:00:00Z',
      calculated_check_in: '2026-06-09T09:00:00Z',
      calculated_check_out: '2026-06-09T18:00:00Z',
      working_hours: 8,
      overtime_hours: 0,
      status: 'normal' as const,
      source: 'webusb_nfc',
      is_auto_completed: false,
      punches: [],
    },
  ],
  is_locked: false,
};

const mockHistory = {
  items: [
    {
      id: 'history-1',
      attendance_id: 'att-123',
      actor_user_id: 'admin-user',
      actor_role: 'admin' as const,
      changed_at: '2026-06-09T10:00:00Z',
      before: {
        check_in: '2026-06-09T08:50:00Z',
        check_out: '2026-06-09T17:50:00Z',
        work_start: null,
        work_end: null,
      },
      after: {
        check_in: '2026-06-09T09:00:00Z',
        check_out: '2026-06-09T18:00:00Z',
        work_start: null,
        work_end: null,
      },
      reason: '手動修正テスト',
    },
  ],
  total: 1,
};

const mockEmptyMonthlyComment = {
  year_month: '2026-06',
  body: '',
  updated_by_user_id: null,
  updated_by_name: null,
  updated_at: null,
};

describe('AttendancePage - History', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    });
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open');
    });
    vi.mocked(attendanceApi.getAttendanceSummary).mockResolvedValue(mockSummaries);
    vi.mocked(attendanceApi.listCorrectionRequests).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(attendanceApi.getMonthlyAttendanceDetail).mockResolvedValue(mockDetail);
    vi.mocked(attendanceApi.getAttendanceHistory).mockResolvedValue(mockHistory);
    vi.mocked(attendanceApi.getMonthlyComment).mockResolvedValue(mockEmptyMonthlyComment);
  });

  it('管理者でログインし、詳細カレンダーで履歴ボタンをクリックすると履歴が表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    // ロード待ち
    await waitFor(() => {
      expect(screen.getByText('月次勤務サマリー')).toBeInTheDocument();
    });

    // 従業員の行をクリックして詳細を表示する
    const userRow = screen.getAllByText('employee')[0].closest('tr')!;
    fireEvent.click(userRow);

    // 詳細カレンダーロード待ち
    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    // 「履歴」ボタンが表示されていることを検証 (モバイルとデスクトップの2つあるためgetAllByRoleを使う)
    const historyBtn = screen.getAllByRole('button', { name: '履歴' })[0];
    expect(historyBtn).toBeInTheDocument();

    // 履歴ボタンをクリック
    fireEvent.click(historyBtn);

    // モーダルが開き、履歴データが表示されることを検証
    await waitFor(() => {
      expect(screen.getByText('変更履歴 (2026-06-09)')).toBeInTheDocument();
      expect(screen.getByText('管理者 (ID: admin-user)')).toBeInTheDocument();
      expect(screen.getByText('手動修正テスト')).toBeInTheDocument();
    });

    // 閉じるボタンのクリックテスト
    const closeBtn = screen.getByRole('button', { name: '閉じる' });
    fireEvent.click(closeBtn);

    await waitFor(() => {
      expect(screen.queryByText('変更履歴 (2026-06-09)')).not.toBeInTheDocument();
    });
  });

  it('ZなしのISO文字列が返された場合もローカルタイムで正しく時刻が表示されること', async () => {
    const mockNaiveHistory = {
      items: [
        {
          id: 'history-2',
          attendance_id: 'att-123',
          actor_user_id: 'admin-user',
          actor_role: 'admin' as const,
          changed_at: '2026-06-09T04:37:36',
          before: {
            check_in: '2026-06-09T04:36:00',
            check_out: null,
            work_start: null,
            work_end: null,
          },
          after: {
            check_in: '2026-06-09T04:00:00',
            check_out: null,
            work_start: null,
            work_end: null,
          },
          reason: 'ローカルタイムテスト',
        },
      ],
      total: 1,
    };
    vi.mocked(attendanceApi.getAttendanceHistory).mockResolvedValue(mockNaiveHistory);

    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getByText('月次勤務サマリー')).toBeInTheDocument();
    });

    const userRow = screen.getAllByText('employee')[0].closest('tr')!;
    fireEvent.click(userRow);

    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    const historyBtn = screen.getAllByRole('button', { name: '履歴' })[0];
    fireEvent.click(historyBtn);

    await waitFor(() => {
      expect(screen.getByText('変更履歴 (2026-06-09)')).toBeInTheDocument();
      expect(screen.getByText('ローカルタイムテスト')).toBeInTheDocument();

      const parseUtcDate = (str: string) => new Date(str.endsWith('Z') ? str : `${str}Z`);
      const expectedBeforeTime = parseUtcDate('2026-06-09T04:36:00').toLocaleTimeString('ja-JP', { hour: '2-digit', minute: '2-digit' });
      const expectedAfterTime = parseUtcDate('2026-06-09T04:00:00').toLocaleTimeString('ja-JP', { hour: '2-digit', minute: '2-digit' });
      expect(screen.getByText(new RegExp(expectedBeforeTime))).toBeInTheDocument();
      expect(screen.getByText(new RegExp(expectedAfterTime))).toBeInTheDocument();
    });
  });

  it('一般従業員でログインした場合も、自身の履歴ボタンが表示され、クリックすると履歴が表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockEmployeeUser)} />);

    // 従業員ログイン時は自動的に詳細が表示される
    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    // 「履歴」ボタンが表示されていることを検証 (モバイルとデスクトップの2つあるためgetAllByRoleを使う)
    const historyBtn = screen.getAllByRole('button', { name: '履歴' })[0];
    expect(historyBtn).toBeInTheDocument();

    // 履歴ボタンをクリック
    fireEvent.click(historyBtn);

    // モーダルが開き、履歴データが表示されることを検証
    await waitFor(() => {
      expect(screen.getByText('変更履歴 (2026-06-09)')).toBeInTheDocument();
      expect(screen.getByText('管理者 (ID: admin-user)')).toBeInTheDocument();
      expect(screen.getByText('手動修正テスト')).toBeInTheDocument();
    });
  });

  it('一般従業員でログインした場合、サマリー・詳細の取得がループせず詳細が表示され続けること', async () => {
    render(<AttendancePage auth={makeAuth(mockEmployeeUser)} />);

    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    // 再取得ループ（詳細の表示・非表示の点滅）が発生しないことを確認
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    expect(attendanceApi.getAttendanceSummary).toHaveBeenCalledTimes(1);
    expect(attendanceApi.getMonthlyAttendanceDetail).toHaveBeenCalledTimes(1);
  });

  it('詳細カレンダーに1週間毎の週次集計行（勤務日数・勤務時間）が表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockEmployeeUser)} />);

    // 従業員ログイン時は自動的に詳細が表示される
    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    // 週次集計が表示されていることを検証 (モバイルとデスクトップの2つあるためgetAllByTextを使う)
    expect(screen.getAllByText(/週次集計/)[0]).toBeInTheDocument();
    expect(screen.getAllByText('勤務: 1日')[0]).toBeInTheDocument();
    expect(screen.getAllByText('8:00').length).toBeGreaterThanOrEqual(2);
  });
});

describe('AttendancePage - Search', () => {
  const mockMultipleSummaries = [
    {
      user_id: 'user-1',
      user_name: 'yamada',
      full_name: '山田太郎',
      email: 'yamada@example.com',
      prescribed_days: 20,
      working_days: 18,
      total_working_hours: 144,
      total_requested_hours: 144,
      total_overtime_hours: 10,
      late_count: 1,
      early_leave_count: 0,
      absence_days: 2,
      incomplete_days: 0,
      alert_count: 1,
      unacknowledged_alert_count: 1,
      yearly_working_hours: 0,
    },
    {
      user_id: 'user-2',
      user_name: 'sato',
      full_name: '佐藤花子',
      email: 'sato@example.com',
      prescribed_days: 20,
      working_days: 15,
      total_working_hours: 120,
      total_requested_hours: 120,
      total_overtime_hours: 5,
      late_count: 0,
      early_leave_count: 1,
      absence_days: 5,
      incomplete_days: 0,
      alert_count: 0,
      unacknowledged_alert_count: 0,
      yearly_working_hours: 0,
    },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(attendanceApi.getAttendanceSummary).mockResolvedValue(mockMultipleSummaries);
    vi.mocked(attendanceApi.listCorrectionRequests).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(attendanceApi.getMonthlyComment).mockResolvedValue(mockEmptyMonthlyComment);
  });

  it('管理者画面で検索ワードを入力すると、合致する従業員のみが表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    // 初期状態では両方表示されていること (モバイルとデスクトップ両方にあるためgetAllByTextを使う)
    await waitFor(() => {
      expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
      expect(screen.getAllByText('sato')[0]).toBeInTheDocument();
    });

    // 検索入力
    const searchInput = screen.getByPlaceholderText('従業員名・氏名で検索...');
    fireEvent.change(searchInput, { target: { value: '山田' } });

    // 山田太郎だけが表示され、佐藤花子は非表示になること
    expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
    expect(screen.queryAllByText('sato')).toHaveLength(0);

    // 検索ワードをクリア
    fireEvent.change(searchInput, { target: { value: '' } });
    expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
    expect(screen.getAllByText('sato')[0]).toBeInTheDocument();
  });

  it('合致する従業員がいない場合、該当なしメッセージが表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
    });

    const searchInput = screen.getByPlaceholderText('従業員名・氏名で検索...');
    fireEvent.change(searchInput, { target: { value: 'tanaka' } });

    expect(screen.queryAllByText('yamada')).toHaveLength(0);
    expect(screen.queryAllByText('sato')).toHaveLength(0);
    expect(screen.getByText('該当する従業員が見つかりません。')).toBeInTheDocument();
  });

  it('クリアボタンをクリックすると検索窓が空になり、全員が表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
    });

    const searchInput = screen.getByPlaceholderText('従業員名・氏名で検索...');
    fireEvent.change(searchInput, { target: { value: '山田' } });
    expect(screen.queryAllByText('sato')).toHaveLength(0);

    // ✕ ボタン（クリアボタン）をクリック
    const clearBtn = screen.getByTitle('検索条件をクリア');
    fireEvent.click(clearBtn);

    expect(searchInput).toHaveValue('');
    expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
    expect(screen.getAllByText('sato')[0]).toBeInTheDocument();
  });

  it('管理者画面でメールアドレスを入力すると、合致する従業員のみが表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getAllByText('yamada')[0]).toBeInTheDocument();
      expect(screen.getAllByText('sato')[0]).toBeInTheDocument();
    });

    const searchInput = screen.getByPlaceholderText('従業員名・氏名で検索...');
    fireEvent.change(searchInput, { target: { value: 'sato@example.com' } });

    expect(screen.getAllByText('sato')[0]).toBeInTheDocument();
    expect(screen.queryAllByText('yamada')).toHaveLength(0);
  });
});

describe('AttendancePage - Guide', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
      this.setAttribute('open', '');
    });
    HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
      this.removeAttribute('open');
    });
    vi.mocked(attendanceApi.getAttendanceSummary).mockResolvedValue(mockSummaries);
    vi.mocked(attendanceApi.listCorrectionRequests).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(attendanceApi.getMonthlyAttendanceDetail).mockResolvedValue(mockDetail);
    vi.mocked(attendanceApi.getMonthlyComment).mockResolvedValue(mockEmptyMonthlyComment);
  });

  it('一般従業員でログインし、使い方ガイドボタンをクリックすると従業員用ガイドが表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockEmployeeUser)} />);

    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    const guideBtn = screen.getByRole('button', { name: '📖 使い方ガイド' });
    expect(guideBtn).toBeInTheDocument();

    fireEvent.click(guideBtn);

    expect(screen.getByText(/勤怠管理画面 使い方ガイド/)).toBeInTheDocument();
    const elements = await screen.findAllByText(/1\. 勤怠記録の修正方法/);
    expect(elements.length).toBeGreaterThan(0);

    const closeBtn = screen.getByText('閉じる');
    fireEvent.click(closeBtn);

    expect(screen.queryByText(/勤怠管理画面 使い方ガイド/)).not.toBeInTheDocument();
  });

  it('管理者でログインし、使い方ガイドボタンをクリックすると管理者用ガイドが表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getByText('月次勤務サマリー')).toBeInTheDocument();
    });

    const guideBtn = screen.getByRole('button', { name: '📖 使い方ガイド' });
    expect(guideBtn).toBeInTheDocument();

    fireEvent.click(guideBtn);

    expect(screen.getByText(/勤怠管理画面 使い方ガイド/)).toBeInTheDocument();
    const elements = await screen.findAllByText(/1\. 勤怠記録の修正方法/);
    expect(elements.length).toBeGreaterThan(0);
  });

  it('管理者でログインし、勤務実績がある従業員の「報告書」ボタンをクリックすると報告書モーダルが開くこと', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getByText('月次勤務サマリー')).toBeInTheDocument();
    });

    const reportBtns = screen.getAllByRole('button', { name: '📄 報告書' });
    // mockSummaries には2人（employee: 勤務実績あり, noworker: 勤務実績なし）
    // デスクトップテーブル + モバイルカードで合計4個のボタンが存在
    expect(reportBtns.length).toBe(4);

    // 勤務実績ありのボタン（最初）は有効
    expect(reportBtns[0]).not.toBeDisabled();
    expect(reportBtns[0]).toHaveAttribute('title', '勤務時間報告書を表示・出力');

    fireEvent.click(reportBtns[0]);

    // 勤務時間報告書モーダルの表示（タイトルまたはプレビューコンテンツ）を確認
    await waitFor(() => {
      expect(screen.getByText(/パートタイム職員等勤務時間報告書/)).toBeInTheDocument();
    });
  });

  it('管理者でログインし、当月に勤務実績がない従業員の「報告書」ボタンは無効化されておりクリックできないこと', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getByText('月次勤務サマリー')).toBeInTheDocument();
    });

    const reportBtns = screen.getAllByRole('button', { name: '📄 報告書' });
    // 2人目（未勤務太郎）のデスクトップボタン
    const noWorkReportBtn = reportBtns[1];
    expect(noWorkReportBtn).toBeDisabled();
    expect(noWorkReportBtn).toHaveAttribute(
      'title',
      '当月の勤務実績がないため報告書を出力できません'
    );

    // クリックしてもモーダルは開かない
    fireEvent.click(noWorkReportBtn);
    expect(screen.queryByText(/パートタイム職員等勤務時間報告書/)).not.toBeInTheDocument();
  });
});

describe('AttendancePage - MonthlyCommentPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(attendanceApi.getAttendanceSummary).mockResolvedValue(mockSummaries);
    vi.mocked(attendanceApi.listCorrectionRequests).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(attendanceApi.getMonthlyAttendanceDetail).mockResolvedValue(mockDetail);
    vi.mocked(attendanceApi.getMonthlyComment).mockResolvedValue(mockEmptyMonthlyComment);
  });

  it('管理者でログインした場合、月次勤務サマリーにコメントパネルが表示されること', async () => {
    render(<AttendancePage auth={makeAuth(mockAdminUser)} />);

    await waitFor(() => {
      expect(screen.getByText('月次勤務サマリー')).toBeInTheDocument();
    });

    expect(screen.getByText('💬 コメント（管理者共有メモ）')).toBeInTheDocument();
  });

  it('一般従業員でログインした場合、コメントパネルは表示されないこと', async () => {
    render(<AttendancePage auth={makeAuth(mockEmployeeUser)} />);

    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    expect(screen.queryByText('💬 コメント（管理者共有メモ）')).not.toBeInTheDocument();
  });
});

describe('AttendancePage - WeeklySummary', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(attendanceApi.getAttendanceSummary).mockResolvedValue(mockSummaries);
    vi.mocked(attendanceApi.listCorrectionRequests).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(attendanceApi.getMonthlyComment).mockResolvedValue(mockEmptyMonthlyComment);
  });

  it('5分刻みの勤務時間の週次集計が丸め誤差で1分ズレないこと', async () => {
    const makeDay = (workDate: string, workingHours: number) => ({
      work_date: workDate,
      attendance_id: `att-${workDate}`,
      has_shift: true,
      is_holiday: false,
      shift_start: `${workDate}T09:00:00Z`,
      shift_end: `${workDate}T10:20:00Z`,
      check_in: `${workDate}T09:00:00Z`,
      check_out: `${workDate}T10:20:00Z`,
      calculated_check_in: `${workDate}T09:00:00Z`,
      calculated_check_out: `${workDate}T10:20:00Z`,
      working_hours: workingHours,
      overtime_hours: 0,
      status: 'normal' as const,
      source: 'webusb_nfc',
      is_auto_completed: false,
      punches: [],
    });

    vi.mocked(attendanceApi.getMonthlyAttendanceDetail).mockResolvedValue({
      user_id: 'employee-user',
      year_month: '2026-06',
      summary: mockSummaries[0],
      days: [
        // 2026-06-01(月)〜06-07(日): 1.33h (1:20) × 3 = 4:00 (float加算だと 3.99 -> 3:59)
        makeDay('2026-06-01', 1.33),
        makeDay('2026-06-02', 1.33),
        makeDay('2026-06-03', 1.33),
        makeDay('2026-06-07', 0),
        // 2026-06-08(月)〜06-14(日): 1.17h (1:10) × 3 = 3:30 (float加算だと 3.51 -> 3:31)
        makeDay('2026-06-08', 1.17),
        makeDay('2026-06-09', 1.17),
        makeDay('2026-06-10', 1.17),
        makeDay('2026-06-14', 0),
      ],
      is_locked: false,
    });

    render(<AttendancePage auth={makeAuth(mockEmployeeUser)} />);

    await waitFor(() => {
      expect(screen.getByText(/日別勤怠詳細/)).toBeInTheDocument();
    });

    expect(screen.getAllByText('4:00').length).toBeGreaterThan(0);
    expect(screen.getAllByText('3:30').length).toBeGreaterThan(0);
    expect(screen.queryByText('3:59')).not.toBeInTheDocument();
    expect(screen.queryByText('3:31')).not.toBeInTheDocument();
  });
});

