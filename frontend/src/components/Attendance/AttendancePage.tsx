import { useCallback, useEffect, useState } from 'react';
import {
  getAttendanceSummary,
  getMonthlyAttendanceDetail,
  downloadAttendanceCsv,
  lockMonth,
  unlockMonth,
  createCorrectionRequest,
  listCorrectionRequests,
  approveCorrectionRequest,
  rejectCorrectionRequest,
  cancelCorrectionRequest,
  getAttendanceHistory,
  createAttendance,
  updateAttendance,
  deleteAttendance,
  importAttendanceCsv,
  acknowledgeAlert,
  unacknowledgeAlert,
  updateAttendanceBreak,
} from '../../api/attendance';
import type { UseAuth } from '../../hooks/useAuth';
import type {
  AttendanceMonthlySummary,
  AttendanceMonthlyDetailResponse,
  DailyAttendanceDetail,
  AttendanceCorrectionRequest,
  AttendanceHistoryEntry,
  AttendanceImportResponse,
} from '../../types/attendance';
import './AttendancePage.css';
import { AttendanceGuideModal } from './AttendanceGuideModal';
import { WorkingHoursReportModal } from './WorkingHoursReportModal';
import { PaymentInfoModal } from './PaymentInfoModal';
import { MonthlyCommentPanel } from './MonthlyCommentPanel';
import { MonthlyEditLogPanel } from './MonthlyEditLogPanel';
import { formatHours, parseUtcDate } from '../../utils/time';

const parseTimeStr = (timeStr: string | null, roundTo5: boolean = false) => {
  if (!timeStr) return { hour: '', minute: '' };
  const parts = timeStr.split(':');
  if (parts.length < 2) return { hour: '', minute: '' };
  let min = parts[1];
  if (roundTo5) {
    const minVal = parseInt(min, 10);
    if (!isNaN(minVal) && minVal % 5 !== 0) {
      const roundedMin = Math.round(minVal / 5) * 5;
      min = String(roundedMin === 60 ? 55 : roundedMin).padStart(2, '0');
    }
  }
  return { hour: parts[0], minute: min };
};

const makeTimeStr = (hour: string, minute: string) => {
  if (!hour && !minute) return '';
  const h = hour || '00';
  const m = minute || '00';
  return `${h}:${m}`;
};

interface Props {
  auth: UseAuth;
}

export function AttendancePage({ auth }: Props) {
  const [yearMonth, setYearMonth] = useState<string>(() => {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    return `${y}-${m}`;
  });

  const [summaries, setSummaries] = useState<AttendanceMonthlySummary[]>([]);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 詳細表示関連
  const [selectedUser, setSelectedUser] = useState<AttendanceMonthlySummary | null>(null);
  const [detailData, setDetailData] = useState<AttendanceMonthlyDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [lockLoading, setLockLoading] = useState(false);
  const [showGuide, setShowGuide] = useState(false);
  const [showEditLogPanel, setShowEditLogPanel] = useState(false);
  // CSVインポート関連
  const [showImportModal, setShowImportModal] = useState(false);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importLoading, setImportLoading] = useState(false);
  const [importResult, setImportResult] = useState<AttendanceImportResponse | null>(null);
  const [importError, setImportError] = useState<string | null>(null);

  // 修正申請関連
  const [correctionRequests, setCorrectionRequests] = useState<AttendanceCorrectionRequest[]>([]);
  const [requestFilter, setRequestFilter] = useState<'all' | 'pending' | 'approved' | 'rejected'>('pending');
  const [showRequestModal, setShowRequestModal] = useState(false);
  const [editMode, setEditMode] = useState<'punch' | 'work'>('work');
  const [showApprovalModal, setShowApprovalModal] = useState(false);
  const [requestFormData, setRequestFormData] = useState({
    attendanceId: '',
    workDate: '',
    requestedCheckIn: '',
    requestedCheckOut: '',
    originalCheckIn: '',
    originalCheckOut: '',
    calculatedCheckIn: '',
    calculatedCheckOut: '',
    shiftStart: '',
    shiftEnd: '',
    requestedCheckInDate: '',
    requestedCheckInTime: '',
    requestedCheckOutDate: '',
    requestedCheckOutTime: '',
    reason: '',
    remarks: '',
  });
  const [approvalFormData, setApprovalFormData] = useState({
    requestId: '',
    action: '' as 'approve' | 'reject',
    comment: '',
  });
  const [selectedRequestForApproval, setSelectedRequestForApproval] = useState<AttendanceCorrectionRequest | null>(null);

  // 変更履歴関連
  const [showHistoryModal, setShowHistoryModal] = useState(false);
  const [historyData, setHistoryData] = useState<AttendanceHistoryEntry[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyWorkDate, setHistoryWorkDate] = useState('');

  // 手動勤怠追加関連 (管理者用)
  const [showPaymentModal, setShowPaymentModal] = useState(false);
  const [showWorkingReportModal, setShowWorkingReportModal] = useState(false);
  const [showAddModal, setShowAddModal] = useState(false);
  const [addEditMode, setAddEditMode] = useState<'punch' | 'work'>('work');
  const [addFormData, setAddFormData] = useState({
    workDate: '',
    checkInDate: '',
    checkInTime: '',
    checkOutDate: '',
    checkOutTime: '',
    reason: '',
  });

  const [resetToAuto, setResetToAuto] = useState(false);

  const isAdmin = auth.user?.role === 'admin';

  const filteredSummaries = summaries.filter((summary) => {
    if (!searchQuery) return true;
    const query = searchQuery.toLowerCase();
    const matchesName = summary.user_name.toLowerCase().includes(query);
    const matchesFullName = summary.full_name
      ? summary.full_name.toLowerCase().includes(query)
      : false;
    const matchesEmail = summary.email
      ? summary.email.toLowerCase().includes(query)
      : false;
    return matchesName || matchesFullName || matchesEmail;
  });

  const handleViewHistory = async (attendanceId: string, workDate: string) => {
    if (!auth.token) return;
    setHistoryLoading(true);
    setHistoryError(null);
    setHistoryWorkDate(workDate);
    setShowHistoryModal(true);
    try {
      const res = await getAttendanceHistory(auth.token, attendanceId);
      setHistoryData(res.items);
    } catch (err) {
      setHistoryError(err instanceof Error ? err.message : '変更履歴の取得に失敗しました');
    } finally {
      setHistoryLoading(false);
    }
  };

  const handleToggleBreak = async (attendanceId: string, currentBreakMinutes: number | undefined) => {
    if (!auth.token || !detailData) return;
    const newBreak = currentBreakMinutes && currentBreakMinutes > 0 ? 0 : 60;
    const actionName = newBreak > 0 ? '休憩(60分)を追加' : '休憩を取消';
    if (!window.confirm(`${actionName}しますか？`)) return;

    try {
      await updateAttendanceBreak(auth.token, attendanceId, newBreak, `ユーザー操作による${actionName}`);
      // Refresh detail data silently
      handleViewDetail(detailData.summary, { silent: true });
      await fetchSummary({ silent: true });
    } catch (err) {
      alert(err instanceof Error ? err.message : '休憩時間の更新に失敗しました');
    }
  };

  const handleOpenAddModal = (workDate: string) => {
    setAddFormData({
      workDate,
      checkInDate: workDate,
      checkInTime: '',
      checkOutDate: workDate,
      checkOutTime: '',
      reason: '',
    });
    setShowAddModal(true);
  };

  const handleSubmitAdd = async () => {
    if (!auth.token) return;
    const targetUserId = selectedUser?.user_id || auth.user?.id;
    if (!targetUserId) return;

    // 5分刻みチェックは addEditMode === 'work' の時だけ適用
    if (addEditMode === 'work') {
      if (addFormData.checkInTime) {
        const parts = addFormData.checkInTime.split(':');
        if (parts.length >= 2) {
          const minutes = parseInt(parts[1], 10);
          if (minutes % 5 !== 0) {
            alert('出勤時刻の分は5分刻み（00, 05, 10...）で指定してください。');
            return;
          }
        }
      }
      if (addFormData.checkOutTime) {
        const parts = addFormData.checkOutTime.split(':');
        if (parts.length >= 2) {
          const minutes = parseInt(parts[1], 10);
          if (minutes % 5 !== 0) {
            alert('退勤時刻の分は5分刻み（00, 05, 10...）で指定してください。');
            return;
          }
        }
      }
    }

    let checkInStr: string | null = null;
    if (addFormData.checkInDate && addFormData.checkInTime) {
      checkInStr = new Date(`${addFormData.checkInDate}T${addFormData.checkInTime}:00`).toISOString();
    }

    let checkOutStr: string | null = null;
    if (addFormData.checkOutDate && addFormData.checkOutTime) {
      checkOutStr = new Date(`${addFormData.checkOutDate}T${addFormData.checkOutTime}:00`).toISOString();
    }

    if (checkInStr && checkOutStr) {
      const inTime = new Date(checkInStr).getTime();
      const outTime = new Date(checkOutStr).getTime();
      if (inTime >= outTime) {
        alert('退勤時刻は出勤時刻より後の日時を指定してください。');
        return;
      }
      const diffHours = (outTime - inTime) / (1000 * 60 * 60);
      if (diffHours >= 24) {
        const days = Math.floor(diffHours / 24);
        if (!window.confirm(`出勤日時から退勤日時まで ${days} 日以上離れています（${diffHours.toFixed(1)}時間）。\n本当にこの日時で追加してよろしいですか？`)) {
          return;
        }
      }
    }

    try {
      if (addEditMode === 'punch') {
        await createAttendance(auth.token, {
          user_id: targetUserId,
          work_date: addFormData.workDate,
          work_start: null,
          work_end: null,
          check_in: checkInStr,
          check_out: checkOutStr,
          edit_mode: 'punch',
          reason: addFormData.reason,
        });
      } else {
        await createAttendance(auth.token, {
          user_id: targetUserId,
          work_date: addFormData.workDate,
          work_start: checkInStr,
          work_end: checkOutStr,
          edit_mode: 'work',
          reason: addFormData.reason,
        });
      }
      setShowAddModal(false);
      // 再読み込み
      await fetchSummary({ silent: true });
      if (selectedUser) {
        const updatedDetail = await getMonthlyAttendanceDetail(auth.token, yearMonth, selectedUser.user_id);
        setDetailData(updatedDetail);
      }
    } catch (err) {
      alert(err instanceof Error ? err.message : '勤怠記録の追加に失敗しました');
    }
  };

  const handleDeleteAttendance = async (attendanceId: string) => {
    if (!auth.token) return;
    if (!window.confirm('この勤怠記録を削除してもよろしいですか？\n削除すると、この記録に関連する変更履歴や申請情報も削除されます。')) {
      return;
    }

    try {
      await deleteAttendance(auth.token, attendanceId);
      // 再読み込み
      await fetchSummary({ silent: true });
      if (selectedUser) {
        const updatedDetail = await getMonthlyAttendanceDetail(auth.token, yearMonth, selectedUser.user_id);
        setDetailData(updatedDetail);
      }
    } catch (err) {
      alert(err instanceof Error ? err.message : '勤怠記録の削除に失敗しました');
    }
  };

  const loadDetail = useCallback(
    async (targetUserId: string, targetMonth: string, options?: { silent?: boolean }) => {
      const isSilent = options?.silent ?? false;
      if (!isSilent) {
        setDetailLoading(true);
      }
      setDetailError(null);
      try {
        const data = await getMonthlyAttendanceDetail(
          auth.token!,
          targetMonth,
          targetUserId
        );
        setDetailData(data);
      } catch (err) {
        console.error(err);
        setDetailError('詳細データの取得に失敗しました。');
      } finally {
        if (!isSilent) {
          setDetailLoading(false);
        }
      }
    },
    [auth.token]
  );

  const handleViewDetail = useCallback(
    async (summary: AttendanceMonthlySummary, options?: { silent?: boolean }) => {
      if (!auth.token) return;
      // すでに選択されている従業員の行を再クリックした場合は選択解除
      if (selectedUser?.user_id === summary.user_id && !options?.silent) {
        setSelectedUser(null);
        setDetailData(null);
        return;
      }
      setSelectedUser(summary);
      loadDetail(summary.user_id, yearMonth, options);
    },
    [auth.token, selectedUser?.user_id, loadDetail, yearMonth]
  );

  const handleOpenReportForUser = useCallback(
    (summary: AttendanceMonthlySummary, e?: React.MouseEvent) => {
      if (e) {
        e.stopPropagation();
      }
      const hasWorked =
        (summary.working_days > 0) ||
        (summary.total_requested_hours > 0) ||
        (summary.total_working_hours > 0);
      if (!hasWorked) {
        return;
      }
      handleViewDetail(summary, { silent: true });
      setShowWorkingReportModal(true);
    },
    [handleViewDetail]
  );

  // サマリー (管理者：全員、一般：自分のみ) の取得
  const fetchSummary = useCallback(
    async (options?: { silent?: boolean }) => {
      if (!auth.token) return;
      const isSilent = options?.silent ?? false;
      if (!isSilent) {
        setLoading(true);
      }
      setError(null);
      try {
        // getAttendanceSummary は、バックエンド側で一般従業員の場合 user_id を自動で自分自身に制限
        const data = await getAttendanceSummary(auth.token, yearMonth);
        setSummaries(data);

        // 選択中のユーザーのサマリー情報も最新データで更新（選択状態・フィルターを崩さず維持）
        setSelectedUser((prevSelected) => {
          if (!prevSelected) return null;
          const updated = data.find((u) => u.user_id === prevSelected.user_id);
          if (!updated) return prevSelected;
          if (JSON.stringify(prevSelected) === JSON.stringify(updated)) {
            return prevSelected;
          }
          return updated;
        });

        // 一般従業員の場合は、自動的に詳細もロードしてあげる
        // (handleViewDetail は選択トグル動作を含み、依存関係経由で再取得ループを起こすため使わない)
        if (!isAdmin && data.length > 0) {
          setSelectedUser(data[0]);
          loadDetail(data[0].user_id, yearMonth, { silent: isSilent });
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : '勤怠データの取得に失敗しました');
      } finally {
        if (!isSilent) {
          setLoading(false);
        }
      }
    },
    [auth.token, yearMonth, isAdmin, loadDetail]
  );

  const handleToggleAlertAcknowledgment = async (date: string, ruleId: string, currentStatus: boolean) => {
    if (!isAdmin || !selectedUser || !auth.token) return;
    try {
      if (currentStatus) {
        await unacknowledgeAlert(auth.token, selectedUser.user_id, date, ruleId);
      } else {
        await acknowledgeAlert(auth.token, selectedUser.user_id, date, ruleId);
      }
      await loadDetail(selectedUser.user_id, yearMonth, { silent: true });
      await fetchSummary({ silent: true });
    } catch (err) {
      console.error('Failed to toggle alert acknowledgment', err);
      alert('アラートの確認状態の更新に失敗しました。');
    }
  };

  useEffect(() => {
    fetchSummary();
  }, [fetchSummary]);

  // 修正申請一覧の取得
  const fetchCorrectionRequests = useCallback(async () => {
    if (!auth.token) return;
    try {
      const data = await listCorrectionRequests(auth.token);
      setCorrectionRequests(data.items);
    } catch (err) {
      console.error('修正申請の取得に失敗しました:', err);
    }
  }, [auth.token]);

  useEffect(() => {
    fetchCorrectionRequests();
  }, [fetchCorrectionRequests]);

  // CSVダウンロード
  const handleDownloadCsv = async (scope: 'summary' | 'detailed') => {
    if (!auth.token) return;
    try {
      const blob = await downloadAttendanceCsv(auth.token, yearMonth, scope);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `kint_attendance_${scope}_${yearMonth}.csv`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'CSVのダウンロードに失敗しました');
    }
  };

  // CSVインポート実行
  const handleImportCsv = async () => {
    if (!auth.token || !importFile) return;
    setImportLoading(true);
    setImportError(null);
    setImportResult(null);
    try {
      const res = await importAttendanceCsv(auth.token, importFile);
      setImportResult(res);
      await fetchSummary();
      if (selectedUser) {
        const updatedDetail = await getMonthlyAttendanceDetail(auth.token, yearMonth, selectedUser.user_id);
        setDetailData(updatedDetail);
      }
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'CSVのインポートに失敗しました');
    } finally {
      setImportLoading(false);
    }
  };


  // ロック/アンロック操作
  const handleLockToggle = async () => {
    if (!auth.token || !isAdmin) return;
    
    const isCurrentlyLocked = detailData?.is_locked ?? false;
    const confirmMsg = isCurrentlyLocked
      ? `${yearMonth} の締めを解除しますか？解除すると打刻や修正が再び可能になります。`
      : `${yearMonth} を締めますか？締めると該当月の打刻・修正ができなくなります。`;
    
    if (!window.confirm(confirmMsg)) return;

    setLockLoading(true);
    try {
      if (isCurrentlyLocked) {
        await unlockMonth(auth.token, yearMonth);
      } else {
        await lockMonth(auth.token, yearMonth);
      }
      // 詳細データを再取得して最新のロック状態を反映
      if (selectedUser) {
        await loadDetail(selectedUser.user_id, yearMonth);
      } else if (!isAdmin && summaries.length > 0) {
        await loadDetail(summaries[0].user_id, yearMonth);
      }
    } catch (err) {
      alert(err instanceof Error ? err.message : 'ロック操作に失敗しました');
    } finally {
      setLockLoading(false);
    }
  };

  const toLocalValues = (isoStr: string | null, fallbackDate: string) => {
    if (!isoStr) return { date: fallbackDate, time: '' };
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return { date: fallbackDate, time: '' };

    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const dd = String(d.getDate()).padStart(2, '0');
    const hh = String(d.getHours()).padStart(2, '0');
    const min = String(d.getMinutes()).padStart(2, '0');
    return { date: `${yyyy}-${mm}-${dd}`, time: `${hh}:${min}` };
  };

  const toUTCISOString = (dateStr: string, timeStr: string) => {
    if (!dateStr || !timeStr) return null;
    const dateParts = dateStr.split('-');
    const timeParts = timeStr.split(':');
    if (dateParts.length !== 3 || timeParts.length < 2) return null;
    const year = parseInt(dateParts[0], 10);
    const month = parseInt(dateParts[1], 10) - 1;
    const day = parseInt(dateParts[2], 10);
    const hours = parseInt(timeParts[0], 10);
    const minutes = parseInt(timeParts[1], 10);
    const d = new Date(year, month, day, hours, minutes);
    if (isNaN(d.getTime())) return null;
    return d.toISOString();
  };

  const handleEditModeChange = (mode: 'punch' | 'work') => {
    setEditMode(mode);
    const targetIn = mode === 'work' ? requestFormData.calculatedCheckIn : requestFormData.originalCheckIn;
    const targetOut = mode === 'work' ? requestFormData.calculatedCheckOut : requestFormData.originalCheckOut;
    const localIn = toLocalValues(targetIn, requestFormData.workDate);
    const localOut = toLocalValues(targetOut, requestFormData.workDate);
    setRequestFormData(prev => ({
      ...prev,
      requestedCheckInDate: localIn.date,
      requestedCheckInTime: localIn.time,
      requestedCheckOutDate: localOut.date,
      requestedCheckOutTime: localOut.time,
    }));
  };

  // 修正申請の作成 / 管理者による直接修正
  const handleOpenRequestModal = (
    attendanceId: string,
    workDate: string,
    checkIn: string | null,
    checkOut: string | null,
    calcIn: string | null = null,
    calcOut: string | null = null,
    shiftStart: string | null = null,
    shiftEnd: string | null = null,
    isManual: boolean = false,
    remarks: string | null = null
  ) => {
    const initialMode = isManual ? 'work' : 'punch';
    setEditMode(initialMode);

    // 管理者であれば、初期表示する修正ターゲット日時は選択されたモード（または既存状態）に合わせる
    const targetIn = isAdmin ? (initialMode === 'work' ? calcIn : checkIn) : checkIn;
    const targetOut = isAdmin ? (initialMode === 'work' ? calcOut : checkOut) : checkOut;

    const localIn = toLocalValues(targetIn, workDate);
    const localOut = toLocalValues(targetOut, workDate);

    setResetToAuto(false);

    setRequestFormData({
      attendanceId,
      workDate,
      requestedCheckIn: targetIn || '',
      requestedCheckOut: targetOut || '',
      originalCheckIn: checkIn || '',
      originalCheckOut: checkOut || '',
      calculatedCheckIn: calcIn || '',
      calculatedCheckOut: calcOut || '',
      shiftStart: shiftStart || '',
      shiftEnd: shiftEnd || '',
      requestedCheckInDate: localIn.date,
      requestedCheckInTime: localIn.time,
      requestedCheckOutDate: localOut.date,
      requestedCheckOutTime: localOut.time,
      reason: '',
      remarks: remarks || '',
    });
    setShowRequestModal(true);
  };

  const handleSubmitRequest = async () => {
    if (!auth.token) return;

    if (!isAdmin && !requestFormData.reason.trim()) {
      alert('修正理由は必須です。');
      return;
    }

    const isoIn = (isAdmin && editMode === 'work' && resetToAuto)
      ? null
      : toUTCISOString(requestFormData.requestedCheckInDate, requestFormData.requestedCheckInTime);
    const isoOut = (isAdmin && editMode === 'work' && resetToAuto)
      ? null
      : toUTCISOString(requestFormData.requestedCheckOutDate, requestFormData.requestedCheckOutTime);

    // 5分刻みチェックは editMode === 'work' の時だけ適用する
    if (isAdmin && editMode === 'work' && !resetToAuto) {
      if (requestFormData.requestedCheckInTime) {
        const parts = requestFormData.requestedCheckInTime.split(':');
        if (parts.length >= 2) {
          const minutes = parseInt(parts[1], 10);
          if (minutes % 5 !== 0) {
            alert('出勤時刻の分は5分刻み（00, 05, 10...）で指定してください。');
            return;
          }
        }
      }
      if (requestFormData.requestedCheckOutTime) {
        const parts = requestFormData.requestedCheckOutTime.split(':');
        if (parts.length >= 2) {
          const minutes = parseInt(parts[1], 10);
          if (minutes % 5 !== 0) {
            alert('退勤時刻の分は5分刻み（00, 05, 10...）で指定してください。');
            return;
          }
        }
      }
    }

    if (!(isAdmin && editMode === 'work' && resetToAuto) && isoIn && isoOut) {
      const inTime = new Date(isoIn).getTime();
      const outTime = new Date(isoOut).getTime();
      if (inTime >= outTime) {
        alert('退勤時刻は出勤時刻より後の日時を指定してください');
        return;
      }
      if (!isAdmin && outTime - inTime <= 5 * 60 * 1000) {
        alert('出勤時刻から5分以内の退勤時刻への修正申請は受け付けられません。');
        return;
      }
      const diffHours = (outTime - inTime) / (1000 * 60 * 60);
      if (diffHours >= 24) {
        const days = Math.floor(diffHours / 24);
        if (!window.confirm(`出勤日時から退勤日時まで ${days} 日以上離れています（${diffHours.toFixed(1)}時間）。\n本当にこの日時で登録してよろしいですか？`)) {
          return;
        }
      }
    }

    try {
      if (isAdmin) {
        if (editMode === 'punch') {
          await updateAttendance(auth.token, requestFormData.attendanceId, {
            work_start: null,
            work_end: null,
            check_in: isoIn,
            check_out: isoOut,
            edit_mode: 'punch',
            reason: requestFormData.reason,
            remarks: requestFormData.remarks || null,
          });
        } else {
          await updateAttendance(auth.token, requestFormData.attendanceId, {
            work_start: isoIn,
            work_end: isoOut,
            reset_to_auto: resetToAuto,
            edit_mode: resetToAuto ? 'auto' : 'work',
            reason: requestFormData.reason,
            remarks: requestFormData.remarks || null,
          });
        }
        alert('勤怠を修正しました');
      } else {
        await createCorrectionRequest(auth.token, {
          attendance_id: requestFormData.attendanceId,
          requested_check_in: isoIn,
          requested_check_out: isoOut,
          reason: requestFormData.reason,
        });
        alert('修正申請を提出しました');
      }
      setShowRequestModal(false);
      await fetchCorrectionRequests();
      if (selectedUser) {
        await loadDetail(selectedUser.user_id, yearMonth);
      }
      if (isAdmin) {
        await fetchSummary({ silent: true });
      }
    } catch (err) {
      alert(err instanceof Error ? err.message : '処理に失敗しました');
    }
  };

  const handleRemarksBlur = async (attendanceId: string, newValue: string, oldValue?: string | null) => {
    const trimmed = newValue.trim();
    if (trimmed === (oldValue || '').trim()) return;
    if (!auth.token) return;

    try {
      const targetPunch = detailData?.days.flatMap(d => d.punches || []).find(p => p.attendance_id === attendanceId);
      await updateAttendance(auth.token, attendanceId, {
        work_start: targetPunch?.calculated_check_in || targetPunch?.check_in || null,
        work_end: targetPunch?.calculated_check_out || targetPunch?.check_out || null,
        reason: '備考の更新',
        remarks: trimmed || null,
      });
      if (selectedUser) {
        await loadDetail(selectedUser.user_id, yearMonth);
      }
    } catch (err) {
      console.error('Failed to update remarks:', err);
    }
  };

  // 修正申請の承認/却下（管理者のみ）
  const handleOpenApprovalModal = (request: AttendanceCorrectionRequest, action: 'approve' | 'reject') => {
    setApprovalFormData({
      requestId: request.id,
      action,
      comment: '',
    });
    setSelectedRequestForApproval(request);
    setShowApprovalModal(true);
  };

  const handleSubmitApproval = async () => {
    if (!auth.token) return;
    
    if (approvalFormData.action === 'reject' && !approvalFormData.comment.trim()) {
      alert('却下する場合はコメントが必須です');
      return;
    }

    try {
      if (approvalFormData.action === 'approve') {
        await approveCorrectionRequest(auth.token, approvalFormData.requestId, approvalFormData.comment || undefined);
        alert('申請を承認しました');
      } else {
        await rejectCorrectionRequest(auth.token, approvalFormData.requestId, approvalFormData.comment);
        alert('申請を却下しました');
      }
      setShowApprovalModal(false);
      setSelectedRequestForApproval(null);
      await fetchCorrectionRequests();
      // 詳細データも再取得（勤怠レコードが更新されている可能性があるため）
      if (selectedUser) {
        await loadDetail(selectedUser.user_id, yearMonth);
      } else if (!isAdmin && summaries.length > 0) {
        await loadDetail(summaries[0].user_id, yearMonth);
      }
      if (approvalFormData.action === 'approve') {
        await fetchSummary({ silent: true });
      }
    } catch (err) {
      alert(err instanceof Error ? err.message : '処理に失敗しました');
    }
  };

  // 修正申請のキャンセル
  const handleCancelRequest = async (requestId: string) => {
    if (!auth.token) return;
    if (!window.confirm('この申請をキャンセルしますか？')) return;

    try {
      await cancelCorrectionRequest(auth.token, requestId);
      alert('申請をキャンセルしました');
      await fetchCorrectionRequests();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'キャンセルに失敗しました');
    }
  };

  const getStatusBadge = (status: DailyAttendanceDetail['status']) => {
    switch (status) {
      case 'normal':
        return <span className="att-badge att-badge--normal">正常</span>;
      case 'late':
        return <span className="att-badge att-badge--late">遅刻</span>;
      case 'early_leave':
        return <span className="att-badge att-badge--early">早退</span>;
      case 'late_and_early':
        return <span className="att-badge att-badge--late-early">遅刻 & 早退</span>;
      case 'absence':
        return <span className="att-badge att-badge--absence">欠勤</span>;
      case 'scheduled':
        return <span className="att-badge att-badge--scheduled">出勤予定</span>;
      case 'incomplete':
        return <span className="att-badge att-badge--incomplete">打刻不整合</span>;
      case 'working':
        return <span className="att-badge att-badge--working">勤務中</span>;
      case 'off_duty':
        return <span className="att-badge att-badge--off-duty">休日等</span>;
      default:
        return <span className="att-badge">{status}</span>;
    }
  };

  const getSourceLabel = (source: string | null) => {
    if (!source) return '-';
    switch (source) {
      case 'webusb_nfc':
        return 'NFC (PaSoRi)';
      case 'web_user_id':
        return 'Web打刻 (ID入力)';
      case 'admin_manual':
        return '管理者修正';
      case 'self_service':
        return '自己申告';
      default:
        return source;
    }
  };

  const renderSource = (source: string | null, deviceName?: string | null) => {
    if (deviceName) return deviceName;
    return getSourceLabel(source);
  };

  const formatTime = (timeStr: string | null) => {
    if (!timeStr) return '-';
    try {
      const d = parseUtcDate(timeStr);
      return d.toLocaleTimeString('ja-JP', { hour: '2-digit', minute: '2-digit' });
    } catch {
      return '-';
    }
  };

  const formatDateTime = (dateTimeStr: string | null) => {
    if (!dateTimeStr) return '-';
    try {
      const d = parseUtcDate(dateTimeStr);
      return d.toLocaleString('ja-JP');
    } catch {
      return '-';
    }
  };

  const formatPunchTime = (calcTime: string | null | undefined, rawTime: string | null | undefined) => {
    if (!calcTime && !rawTime) return '-';
    const calcStr = calcTime ? formatTime(calcTime) : '-';
    const rawStr = rawTime ? formatTime(rawTime) : '-';
    return (
      <span className="att-punch-time-combined">
        <span className="att-punch-time-calc">{calcStr}</span>
        <span className="att-punch-time-raw">({rawStr})</span>
      </span>
    );
  };



  const getDayOfWeek = (dateStr: string) => {
    const weekday = ['日', '月', '火', '水', '木', '金', '土'];
    const d = new Date(dateStr);
    const day = d.getDay();
    let className = 'att-day-normal';
    if (day === 0) className = 'att-day-sunday';
    if (day === 6) className = 'att-day-saturday';
    return <span className={className}>({weekday[day]})</span>;
  };

  const calculateWorkingHours = (
    checkIn: Date | null,
    checkOut: Date | null,
    shiftStartStr: string | null | undefined,
    shiftEndStr: string | null | undefined
  ) => {
    if (!checkIn || !checkOut) return 0;

    const shiftStart = shiftStartStr ? new Date(shiftStartStr) : null;
    const shiftEnd = shiftEndStr ? new Date(shiftEndStr) : null;

    // 出勤丸め
    let calcIn = new Date(checkIn.getTime());
    calcIn.setSeconds(0, 0);
    calcIn.setMilliseconds(0);
    if (shiftStart && calcIn.getTime() <= shiftStart.getTime()) {
      calcIn = shiftStart;
    } else {
      const min = calcIn.getMinutes();
      const roundedMin = Math.floor(min / 5) * 5;
      calcIn.setMinutes(roundedMin);
    }

    // 退勤丸め
    let calcOut = new Date(checkOut.getTime());
    calcOut.setSeconds(0, 0);
    calcOut.setMilliseconds(0);
    if (shiftEnd && calcOut.getTime() >= shiftEnd.getTime()) {
      calcOut = shiftEnd;
    } else {
      const min = calcOut.getMinutes();
      const roundedMin = Math.ceil(min / 5) * 5;
      if (roundedMin === 60) {
        calcOut.setHours(calcOut.getHours() + 1);
        calcOut.setMinutes(0);
      } else {
        calcOut.setMinutes(roundedMin);
      }
    }

    const ms = calcOut.getTime() - calcIn.getTime();
    return ms > 0 ? ms / (1000 * 60 * 60) : 0;
  };

  const getRequestDiff = () => {
    const origIn = requestFormData.originalCheckIn ? parseUtcDate(requestFormData.originalCheckIn) : null;
    const origOut = requestFormData.originalCheckOut ? parseUtcDate(requestFormData.originalCheckOut) : null;

    const calcOrigIn = requestFormData.calculatedCheckIn ? parseUtcDate(requestFormData.calculatedCheckIn) : null;
    const calcOrigOut = requestFormData.calculatedCheckOut ? parseUtcDate(requestFormData.calculatedCheckOut) : null;

    const isoIn = toUTCISOString(requestFormData.requestedCheckInDate, requestFormData.requestedCheckInTime);
    const isoOut = toUTCISOString(requestFormData.requestedCheckOutDate, requestFormData.requestedCheckOutTime);
    const reqIn = isoIn ? parseUtcDate(isoIn) : null;
    const reqOut = isoOut ? parseUtcDate(isoOut) : null;

    const formatLocalDateAndTime = (d: Date | null) => {
      if (!d) return '未打刻';
      const year = d.getFullYear();
      const month = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      const hh = String(d.getHours()).padStart(2, '0');
      const min = String(d.getMinutes()).padStart(2, '0');
      return `${year}-${month}-${day} ${hh}:${min}`;
    };

    const origHours = calcOrigIn && calcOrigOut ? (calcOrigOut.getTime() - calcOrigIn.getTime()) / (1000 * 60 * 60) : 0;
    const reqHours = (isAdmin && editMode === 'work')
      ? (reqIn && reqOut ? Math.max(0, (reqOut.getTime() - reqIn.getTime()) / (1000 * 60 * 60)) : 0)
      : calculateWorkingHours(reqIn, reqOut, requestFormData.shiftStart, requestFormData.shiftEnd);
    const hoursDiff = reqHours - origHours;

    return {
      origInStr: formatLocalDateAndTime(origIn),
      origOutStr: formatLocalDateAndTime(origOut),
      reqInStr: formatLocalDateAndTime(reqIn),
      reqOutStr: formatLocalDateAndTime(reqOut),
      origHours,
      reqHours,
      hoursDiff,
      isIncomplete: !reqIn || !reqOut,
    };
  };

  const getApprovalDiff = (request: AttendanceCorrectionRequest | null) => {
    if (!request) {
      return {
        origInStr: '未打刻',
        origOutStr: '未打刻',
        reqInStr: '未打刻',
        reqOutStr: '未打刻',
        origHours: 0,
        reqHours: 0,
        hoursDiff: 0,
      };
    }

    const origIn = request.original_check_in ? parseUtcDate(request.original_check_in) : null;
    const origOut = request.original_check_out ? parseUtcDate(request.original_check_out) : null;
    const reqIn = request.requested_check_in ? parseUtcDate(request.requested_check_in) : null;
    const reqOut = request.requested_check_out ? parseUtcDate(request.requested_check_out) : null;

    const formatLocalDateAndTime = (d: Date | null) => {
      if (!d) return '未打刻';
      const year = d.getFullYear();
      const month = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      const hh = String(d.getHours()).padStart(2, '0');
      const min = String(d.getMinutes()).padStart(2, '0');
      return `${year}-${month}-${day} ${hh}:${min}`;
    };

    // detailData.days から該当する日のシフト開始・終了時間を見つける
    const requestDateStr = request.work_date;
    const targetDay = detailData?.days.find(d => d.work_date === requestDateStr);
    const shiftStart = targetDay?.shift_start;
    const shiftEnd = targetDay?.shift_end;

    // 修正前の勤務時間は、すでにDB上の丸め後の calculated_check_in / calculated_check_out から計算するのが最も正確
    const calcOrigIn = targetDay?.calculated_check_in ? parseUtcDate(targetDay.calculated_check_in) : null;
    const calcOrigOut = targetDay?.calculated_check_out ? parseUtcDate(targetDay.calculated_check_out) : null;

    const origHours = calcOrigIn && calcOrigOut 
      ? (calcOrigOut.getTime() - calcOrigIn.getTime()) / (1000 * 60 * 60) 
      : calculateWorkingHours(origIn, origOut, shiftStart, shiftEnd);

    const reqHours = calculateWorkingHours(reqIn, reqOut, shiftStart, shiftEnd);
    const hoursDiff = reqHours - origHours;

    return {
      origInStr: formatLocalDateAndTime(origIn),
      origOutStr: formatLocalDateAndTime(origOut),
      reqInStr: formatLocalDateAndTime(reqIn),
      reqOutStr: formatLocalDateAndTime(reqOut),
      origHours,
      reqHours,
      hoursDiff,
    };
  };

  const renderDetailDays = (days: DailyAttendanceDetail[]) => {
    let weeklyWorkingDays = 0;
    let weeklyWorkingMinutes = 0;
    const rows: React.ReactNode[] = [];

    days.forEach((day, index) => {
      const hasPunch = (day.punches && day.punches.length > 0) || day.check_in !== null;
      if (hasPunch) {
        weeklyWorkingDays += 1;
      }
      if (day.working_hours) {
        weeklyWorkingMinutes += Math.round(day.working_hours * 60);
      }

      const isAbsence = day.status === 'absence';
      const isHighlight = day.is_holiday || !day.has_shift;

      rows.push(
        <tr
          key={day.work_date}
          className={`${isAbsence ? 'tr--absence' : ''} ${isHighlight ? 'tr--holiday' : ''}`}
        >
          <td>
            {day.work_date} {getDayOfWeek(day.work_date)}
          </td>
          <td>
            {day.shifts && day.shifts.length > 0 ? (
              <div className="att-multiple-shifts">
                {day.shifts.map((s, idx) => (
                  <div key={idx} className="att-shift-item">
                    {formatTime(s.start_time)} 〜 {formatTime(s.end_time)}
                  </div>
                ))}
              </div>
            ) : day.has_shift && day.shift_start && day.shift_end ? (
              <span>
                {formatTime(day.shift_start)} 〜 {formatTime(day.shift_end)}
              </span>
            ) : (
              <span className="att-text--muted">公休</span>
            )}
          </td>
          <td>
            {day.punches && day.punches.length > 0 ? (
              <div className="att-multiple-punches">
                {day.punches.map((p, idx) => (
                  <div key={idx} className="att-punch-item">
                    {formatPunchTime(p.calculated_check_in, p.check_in)}
                  </div>
                ))}
              </div>
            ) : (
              formatPunchTime(day.calculated_check_in, day.check_in)
            )}
          </td>
          <td>
            {day.punches && day.punches.length > 0 ? (
              <div className="att-multiple-punches">
                {day.punches.map((p, idx) => (
                  <div key={idx} className="att-punch-item">
                    {formatPunchTime(p.calculated_check_out, p.check_out)}
                  </div>
                ))}
              </div>
            ) : (
              formatPunchTime(day.calculated_check_out, day.check_out)
            )}
          </td>
          <td>{formatHours(day.working_hours)}</td>
          <td>
            {getStatusBadge(day.status)}
            {day.daily_alerts && day.daily_alerts.length > 0 && (
              <div style={{ marginTop: '4px', display: 'flex', flexDirection: 'column', gap: '2px' }}>
                {day.daily_alerts.map((alert, idx) => (
                  <div key={idx} className="att-daily-alert" style={{ display: 'flex', alignItems: 'flex-start', gap: '4px', opacity: alert.is_acknowledged ? 0.6 : 1 }}>
                    <input
                      type="checkbox"
                      checked={alert.is_acknowledged}
                      disabled={!isAdmin || (detailData && detailData.is_locked) || lockLoading}
                      onChange={() => handleToggleAlertAcknowledgment(day.work_date, alert.rule_id, alert.is_acknowledged)}
                      style={{ marginTop: '2px' }}
                    />
                    <span style={{ textDecoration: alert.is_acknowledged ? 'line-through' : 'none' }}>
                      {alert.message}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </td>
          <td>
            {day.punches && day.punches.length > 0 ? (
              <div className="att-multiple-punches">
                {day.punches.map((p, idx) => (
                  <div key={idx} className="att-punch-item">
                    {renderSource(p.source ?? null, p.device_name)}
                  </div>
                ))}
              </div>
            ) : (
              <>
                {renderSource(day.source, day.device_name)}
                {day.is_auto_completed && (
                  <span className="att-badge att-badge--auto-completed" style={{ marginLeft: '6px' }}>
                    自動補完
                  </span>
                )}
              </>
            )}
          </td>
          <td>
            {day.punches && day.punches.length > 0 ? (
              <div className="att-multiple-punches">
                {day.punches.map((p, idx) => (
                  <div key={idx} className="att-punch-item" style={{ fontStyle: 'italic', color: '#586069' }}>
                    {p.overtime_reason || '-'}
                  </div>
                ))}
              </div>
            ) : (
              '-'
            )}
          </td>
          <td>
            {day.punches && day.punches.length > 0 ? (
              <div className="att-multiple-punches">
                {day.punches.map((p, idx) => (
                  <div key={idx} className="att-punch-item">
                    {detailData && !detailData.is_locked && p.attendance_id ? (
                      <input
                        type="text"
                        style={{
                          width: '100%',
                          minWidth: '110px',
                          padding: '3px 6px',
                          fontSize: '12px',
                          border: '1px solid #d1d5db',
                          borderRadius: '4px'
                        }}
                        defaultValue={p.remarks || ''}
                        placeholder="備考を入力"
                        onBlur={(e) => handleRemarksBlur(p.attendance_id!, e.target.value, p.remarks)}
                      />
                    ) : (
                      <span>{p.remarks || '-'}</span>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              '-'
            )}
          </td>
          <td>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
              {day.punches && day.punches.length > 0 ? (
                <div className="att-multiple-punches" style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                  {day.punches.map((p, idx) => (
                    <div key={idx} className="att-punch-item" style={{ display: 'flex', gap: '4px', alignItems: 'center', whiteSpace: 'nowrap' }}>
                      {detailData && !detailData.is_locked && p.attendance_id && (
                        <>
                          <button
                            type="button"
                            className="att-btn att-btn--small"
                            onClick={() =>
                              handleOpenRequestModal(
                                p.attendance_id!,
                                day.work_date,
                                p.check_in,
                                p.check_out,
                                p.calculated_check_in,
                                p.calculated_check_out,
                                day.shift_start,
                                day.shift_end,
                                p.is_manual_work_time,
                                p.remarks
                              )
                            }
                          >
                            {isAdmin ? '修正' : '修正申請'}
                          </button>
                          {isAdmin && (
                            <button
                              type="button"
                              className="att-btn att-btn--small"
                              style={{ background: '#d73a49', color: '#fff' }}
                              onClick={() => handleDeleteAttendance(p.attendance_id!)}
                            >
                              削除
                            </button>
                          )}
                        </>
                      )}
                      {p.attendance_id && (
                        <button
                          type="button"
                          className="att-btn att-btn--small att-btn--secondary"
                          onClick={() => handleViewHistory(p.attendance_id!, day.work_date)}
                        >
                          履歴
                        </button>
                      )}
                      {p.attendance_id && detailData && !detailData.is_locked && (isAdmin || auth.user?.id === detailData.summary.user_id) && (
                        <button
                          type="button"
                          className={`att-btn att-btn--small ${p.break_minutes && p.break_minutes > 0 ? 'att-btn--secondary' : ''}`}
                          onClick={() => handleToggleBreak(p.attendance_id!, p.break_minutes)}
                        >
                          {p.break_minutes && p.break_minutes > 0 ? '休憩取消' : '休憩(60分)'}
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                day.attendance_id && (
                  <div style={{ display: 'flex', gap: '4px', alignItems: 'center', whiteSpace: 'nowrap' }}>
                    {detailData && !detailData.is_locked && (
                      <>
                        <button
                          type="button"
                          className="att-btn att-btn--small"
                          onClick={() =>
                            handleOpenRequestModal(
                              day.attendance_id!,
                              day.work_date,
                              day.check_in,
                              day.check_out,
                              day.calculated_check_in,
                              day.calculated_check_out,
                              day.shift_start,
                              day.shift_end,
                              day.is_manual_work_time
                            )
                          }
                        >
                          {isAdmin ? '修正' : '修正申請'}
                        </button>
                        {isAdmin && (
                          <button
                            type="button"
                            className="att-btn att-btn--small"
                            style={{ background: '#d73a49', color: '#fff' }}
                            onClick={() => handleDeleteAttendance(day.attendance_id!)}
                          >
                            削除
                          </button>
                        )}
                      </>
                    )}
                    <button
                      type="button"
                      className="att-btn att-btn--small att-btn--secondary"
                      onClick={() => handleViewHistory(day.attendance_id!, day.work_date)}
                    >
                      履歴
                    </button>
                    {detailData && !detailData.is_locked && (isAdmin || auth.user?.id === detailData.summary.user_id) && (
                      <button
                        type="button"
                        className={`att-btn att-btn--small ${day.break_minutes && day.break_minutes > 0 ? 'att-btn--secondary' : ''}`}
                        onClick={() => handleToggleBreak(day.attendance_id!, day.break_minutes)}
                      >
                        {day.break_minutes && day.break_minutes > 0 ? '休憩取消' : '休憩(60分)'}
                      </button>
                    )}
                  </div>
                )
              )}

              {/* 管理者用：勤怠追加ボタンを常に表示 */}
              {detailData && !detailData.is_locked && isAdmin && (
                <div style={{ display: 'flex', marginTop: '2px' }}>
                  <button
                    type="button"
                    className="att-btn att-btn--small"
                    style={{ background: '#2ea44f', color: '#fff' }}
                    onClick={() => handleOpenAddModal(day.work_date)}
                  >
                    追加
                  </button>
                </div>
              )}

              {/* 一般ユーザーでレコードがない場合 */}
              {!day.attendance_id && (!day.punches || day.punches.length === 0) && !isAdmin && (
                <span className="att-text--muted">-</span>
              )}
            </div>
          </td>
        </tr>
      );

      // 週次集計の挿入判定 (日曜日、または月の最終日)
      const d = new Date(day.work_date);
      const isSunday = d.getDay() === 0;
      const isLastDay = index === days.length - 1;

      if (isSunday || isLastDay) {
        rows.push(
          <tr key={`weekly-${day.work_date}`} className="att-table__weekly-summary">
            <td colSpan={4} style={{ textAlign: 'right' }}>週次集計:</td>
            <td>{weeklyWorkingMinutes > 0 ? formatHours(weeklyWorkingMinutes / 60) : '-'}</td>
            <td>
              <span className="att-badge att-badge--weekly">
                勤務: {weeklyWorkingDays}日
              </span>
            </td>
            <td colSpan={2}>
              {day.weekly_alerts && day.weekly_alerts.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
                  {day.weekly_alerts.map((alert, idx) => (
                    <div key={idx} className="att-daily-alert" style={{ display: 'flex', alignItems: 'flex-start', gap: '4px', opacity: alert.is_acknowledged ? 0.6 : 1 }}>
                      <input
                        type="checkbox"
                        checked={alert.is_acknowledged}
                        disabled={!isAdmin || (detailData && detailData.is_locked) || lockLoading}
                        onChange={() => handleToggleAlertAcknowledgment(day.work_date, alert.rule_id, alert.is_acknowledged)}
                        style={{ marginTop: '2px' }}
                      />
                      <span style={{ textDecoration: alert.is_acknowledged ? 'line-through' : 'none' }}>
                        {alert.message}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </td>
          </tr>
        );
        weeklyWorkingDays = 0;
        weeklyWorkingMinutes = 0;
      }
    });

    return rows;
  };

  const renderMobileDetailCards = (days: DailyAttendanceDetail[]) => {
    let weeklyWorkingDays = 0;
    let weeklyWorkingMinutes = 0;
    const cards: React.ReactNode[] = [];

    days.forEach((day, index) => {
      const hasPunch = (day.punches && day.punches.length > 0) || day.check_in !== null;
      if (hasPunch) weeklyWorkingDays += 1;
      if (day.working_hours) weeklyWorkingMinutes += Math.round(day.working_hours * 60);

      const isAbsence = day.status === 'absence';
      const isHighlight = day.is_holiday || !day.has_shift;

      const hasActions = (day.punches && day.punches.length > 0) ||
        day.attendance_id ||
        (detailData && !detailData.is_locked && isAdmin);

      cards.push(
        <div
          key={day.work_date}
          className={`att-mobile-card ${isAbsence ? 'att-mobile-card--absence' : ''} ${isHighlight ? 'att-mobile-card--holiday' : ''}`}
        >
          <div className="att-mobile-card__header">
            <span className="att-mobile-card__date">
              {day.work_date} {getDayOfWeek(day.work_date)}
            </span>
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: '4px' }}>
              {getStatusBadge(day.status)}
              {day.daily_alerts && day.daily_alerts.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: '2px' }}>
                  {day.daily_alerts.map((alert, idx) => (
                    <div key={idx} className="att-daily-alert" style={{ textAlign: 'right', display: 'flex', alignItems: 'center', gap: '4px', opacity: alert.is_acknowledged ? 0.6 : 1 }}>
                      <input
                        type="checkbox"
                        checked={alert.is_acknowledged}
                        disabled={!isAdmin || (detailData && detailData.is_locked) || lockLoading}
                        onChange={() => handleToggleAlertAcknowledgment(day.work_date, alert.rule_id, alert.is_acknowledged)}
                      />
                      <span style={{ textDecoration: alert.is_acknowledged ? 'line-through' : 'none' }}>
                        {alert.message}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
          <div className="att-mobile-card__body">
            <div className="att-mobile-card__row">
              <span className="att-mobile-card__label">シフト</span>
              <span className="att-mobile-card__value">
                {day.shifts && day.shifts.length > 0 ? (
                  day.shifts.map((s, idx) => (
                    <div key={idx}>{formatTime(s.start_time)} 〜 {formatTime(s.end_time)}</div>
                  ))
                ) : day.has_shift && day.shift_start && day.shift_end ? (
                  <span>{formatTime(day.shift_start)} 〜 {formatTime(day.shift_end)}</span>
                ) : (
                  <span className="att-text--muted">公休</span>
                )}
              </span>
            </div>

            {/* 複数打刻: 各打刻をサブカードとしてグループ化 */}
            {day.punches && day.punches.length > 1 ? (
              <div className="att-mobile-card__punch-list">
                {day.punches.map((p, idx) => (
                  <div key={idx} className="att-mobile-punch-sub">
                    <div className="att-mobile-punch-sub__header">
                      <span className="att-mobile-punch-sub__index">#{idx + 1}</span>
                      <span className="att-mobile-punch-sub__source">{renderSource(p.source ?? null, p.device_name)}</span>
                    </div>
                    <div className="att-mobile-card__times">
                      <div className="att-mobile-card__time-block">
                        <span className="att-mobile-card__label">出勤</span>
                        <span className="att-mobile-card__value">
                          {formatPunchTime(p.calculated_check_in, p.check_in)}
                        </span>
                      </div>
                      <div className="att-mobile-card__time-block">
                        <span className="att-mobile-card__label">退勤</span>
                        <span className="att-mobile-card__value">
                          {formatPunchTime(p.calculated_check_out, p.check_out)}
                        </span>
                      </div>
                    </div>
                    {p.overtime_reason && (
                      <div className="att-mobile-card__row" style={{ marginTop: '4px' }}>
                        <span className="att-mobile-card__label">超過理由</span>
                        <span className="att-mobile-card__value" style={{ fontStyle: 'italic', color: '#586069' }}>
                          {p.overtime_reason}
                        </span>
                      </div>
                    )}
                    {(detailData && !detailData.is_locked && p.attendance_id || p.attendance_id) && (
                      <div className="att-mobile-punch-sub__actions">
                        {detailData && !detailData.is_locked && p.attendance_id && (
                          <>
                            <button
                              type="button"
                              className="att-btn att-btn--small"
                              onClick={() =>
                                handleOpenRequestModal(
                                  p.attendance_id!,
                                  day.work_date,
                                  p.check_in,
                                  p.check_out,
                                  p.calculated_check_in,
                                  p.calculated_check_out,
                                  day.shift_start,
                                  day.shift_end,
                                  p.is_manual_work_time
                                )
                              }
                            >
                              {isAdmin ? '修正' : '修正申請'}
                            </button>
                            {isAdmin && (
                              <button
                                type="button"
                                className="att-btn att-btn--small"
                                style={{ background: '#d73a49', color: '#fff' }}
                                onClick={() => handleDeleteAttendance(p.attendance_id!)}
                              >
                                削除
                              </button>
                            )}
                          </>
                        )}
                        {p.attendance_id && (
                          <button
                            type="button"
                            className="att-btn att-btn--small att-btn--secondary"
                            onClick={() => handleViewHistory(p.attendance_id!, day.work_date)}
                          >
                            履歴
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <>
                {/* 単一打刻: 従来通りのレイアウト */}
                <div className="att-mobile-card__times">
                  <div className="att-mobile-card__time-block">
                    <span className="att-mobile-card__label">出勤</span>
                    <span className="att-mobile-card__value">
                      {day.punches && day.punches.length > 0 ? (
                        formatPunchTime(day.punches[0].calculated_check_in, day.punches[0].check_in)
                      ) : (
                        formatPunchTime(day.calculated_check_in, day.check_in)
                      )}
                    </span>
                  </div>
                  <div className="att-mobile-card__time-block">
                    <span className="att-mobile-card__label">退勤</span>
                    <span className="att-mobile-card__value">
                      {day.punches && day.punches.length > 0 ? (
                        formatPunchTime(day.punches[0].calculated_check_out, day.punches[0].check_out)
                      ) : (
                        formatPunchTime(day.calculated_check_out, day.check_out)
                      )}
                    </span>
                  </div>
                </div>

                <div className="att-mobile-card__row">
                  <span className="att-mobile-card__label">打刻元</span>
                  <span className="att-mobile-card__value">
                    {day.punches && day.punches.length > 0 ? (
                      renderSource(day.punches[0].source ?? null, day.punches[0].device_name)
                    ) : (
                      <>
                        {renderSource(day.source, day.device_name)}
                        {day.is_auto_completed && (
                          <span className="att-badge att-badge--auto-completed" style={{ marginLeft: '6px' }}>
                            自動補完
                          </span>
                        )}
                      </>
                    )}
                  </span>
                </div>
                {day.punches && day.punches.length === 1 && day.punches[0].overtime_reason && (
                  <div className="att-mobile-card__row">
                    <span className="att-mobile-card__label">超過理由</span>
                    <span className="att-mobile-card__value" style={{ fontStyle: 'italic', color: '#586069' }}>
                      {day.punches[0].overtime_reason}
                    </span>
                  </div>
                )}
              </>
            )}

            <div className="att-mobile-card__hours">
              <div className="att-mobile-card__hour-item">
                <span className="att-mobile-card__label">勤務時間</span>
                <span className="att-mobile-card__value att-mobile-card__value--bold">
                  {formatHours(day.working_hours)}
                </span>
              </div>
            </div>
          </div>

          {/* 単一打刻 or 打刻なし時のアクションボタン */}
          {!(day.punches && day.punches.length > 1) && hasActions && (
            <div className="att-mobile-card__actions">
              {day.punches && day.punches.length === 1 ? (
                <div className="att-mobile-card__action-row">
                  {detailData && !detailData.is_locked && day.punches[0].attendance_id && (
                    <>
                      <button
                        type="button"
                        className="att-btn att-btn--small"
                        onClick={() =>
                          handleOpenRequestModal(
                            day.punches![0].attendance_id!,
                            day.work_date,
                            day.punches![0].check_in,
                            day.punches![0].check_out,
                            day.punches![0].calculated_check_in,
                            day.punches![0].calculated_check_out,
                            day.shift_start,
                            day.shift_end,
                            day.punches![0].is_manual_work_time
                          )
                        }
                      >
                        {isAdmin ? '修正' : '修正申請'}
                      </button>
                      {isAdmin && (
                        <button
                          type="button"
                          className="att-btn att-btn--small"
                          style={{ background: '#d73a49', color: '#fff' }}
                          onClick={() => handleDeleteAttendance(day.punches![0].attendance_id!)}
                        >
                          削除
                        </button>
                      )}
                    </>
                  )}
                  {day.punches[0].attendance_id && (
                    <button
                      type="button"
                      className="att-btn att-btn--small att-btn--secondary"
                      onClick={() => handleViewHistory(day.punches![0].attendance_id!, day.work_date)}
                    >
                      履歴
                    </button>
                  )}
                </div>
              ) : day.attendance_id ? (
                <div className="att-mobile-card__action-row">
                  {detailData && !detailData.is_locked && (
                    <>
                      <button
                        type="button"
                        className="att-btn att-btn--small"
                        onClick={() =>
                          handleOpenRequestModal(
                            day.attendance_id!,
                            day.work_date,
                            day.check_in,
                            day.check_out,
                            day.calculated_check_in,
                            day.calculated_check_out,
                            day.shift_start,
                            day.shift_end,
                            day.is_manual_work_time
                          )
                        }
                      >
                        {isAdmin ? '修正' : '修正申請'}
                      </button>
                      {isAdmin && (
                        <button
                          type="button"
                          className="att-btn att-btn--small"
                          style={{ background: '#d73a49', color: '#fff' }}
                          onClick={() => handleDeleteAttendance(day.attendance_id!)}
                        >
                          削除
                        </button>
                      )}
                    </>
                  )}
                  <button
                    type="button"
                    className="att-btn att-btn--small att-btn--secondary"
                    onClick={() => handleViewHistory(day.attendance_id!, day.work_date)}
                  >
                    履歴
                  </button>
                </div>
              ) : null}

              {detailData && !detailData.is_locked && isAdmin && (
                <button
                  type="button"
                  className="att-btn att-btn--small"
                  style={{ background: '#2ea44f', color: '#fff' }}
                  onClick={() => handleOpenAddModal(day.work_date)}
                >
                  追加
                </button>
              )}
            </div>
          )}

          {/* 複数打刻時の管理者追加ボタン */}
          {day.punches && day.punches.length > 1 && detailData && !detailData.is_locked && isAdmin && (
            <div className="att-mobile-card__actions">
              <button
                type="button"
                className="att-btn att-btn--small"
                style={{ background: '#2ea44f', color: '#fff' }}
                onClick={() => handleOpenAddModal(day.work_date)}
              >
                追加
              </button>
            </div>
          )}
        </div>
      );

      // 週次集計
      const d = new Date(day.work_date);
      const isSunday = d.getDay() === 0;
      const isLastDay = index === days.length - 1;

      if (isSunday || isLastDay) {
        cards.push(
          <div key={`weekly-${day.work_date}`} className="att-mobile-weekly-summary">
            <span className="att-mobile-weekly-summary__title">📊 週次集計</span>
            <div className="att-mobile-weekly-summary__data">
              <span>勤務: {weeklyWorkingDays}日</span>
              <span>{weeklyWorkingMinutes > 0 ? formatHours(weeklyWorkingMinutes / 60) : '-'}</span>
            </div>
            {day.weekly_alerts && day.weekly_alerts.length > 0 && (
              <div style={{ marginTop: '8px', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '4px' }}>
                {day.weekly_alerts.map((alert, idx) => (
                  <div key={idx} className="att-daily-alert" style={{ display: 'flex', alignItems: 'center', gap: '4px', opacity: alert.is_acknowledged ? 0.6 : 1 }}>
                    <input
                      type="checkbox"
                      checked={alert.is_acknowledged}
                      disabled={!isAdmin || (detailData && detailData.is_locked) || lockLoading}
                      onChange={() => handleToggleAlertAcknowledgment(day.work_date, alert.rule_id, alert.is_acknowledged)}
                    />
                    <span style={{ textDecoration: alert.is_acknowledged ? 'line-through' : 'none' }}>
                      {alert.message}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        );
        weeklyWorkingDays = 0;
        weeklyWorkingMinutes = 0;
      }
    });

    return cards;
  };

  return (
    <div className="attendance-page">
      <div className="attendance-page__header">
        <h1 className="attendance-page__title">勤怠管理</h1>
        <div className="attendance-page__controls">
          <div className="attendance-page__month-selector">
            <label htmlFor="yearMonth" className="attendance-page__label">
              対象年月:
            </label>
            <input
              id="yearMonth"
              type="month"
              value={yearMonth}
              onChange={(e) => {
                setYearMonth(e.target.value);
                setSelectedUser(null);
                setDetailData(null);
                setSearchQuery('');
              }}
              className="attendance-page__input"
            />
          </div>

          <button
            type="button"
            className="att-btn att-btn--secondary"
            onClick={() => setShowGuide(true)}
            style={{ display: 'inline-flex', alignItems: 'center', gap: '0.25rem', marginRight: '8px' }}
          >
            <span>📖</span> 使い方ガイド
          </button>

          {!isAdmin && (
            <button
              type="button"
              className={`att-btn ${showEditLogPanel ? 'att-btn--primary' : 'att-btn--secondary'}`}
              onClick={() => setShowEditLogPanel((prev) => !prev)}
              style={{ display: 'inline-flex', alignItems: 'center', gap: '0.25rem', marginRight: '8px' }}
            >
              📝 編集ログ
            </button>
          )}

          {isAdmin && (
            <div className="attendance-page__csv-buttons">
              <button
                type="button"
                className="att-btn att-btn--secondary"
                onClick={() => {
                  setShowImportModal(true);
                  setImportFile(null);
                  setImportResult(null);
                  setImportError(null);
                }}
              >
                📥 報告書CSVインポート
              </button>
              <button
                type="button"
                className="att-btn att-btn--secondary"
                onClick={() => handleDownloadCsv('summary')}
              >
                サマリー出力 (CSV)
              </button>
              <button
                type="button"
                className="att-btn att-btn--primary"
                onClick={() => handleDownloadCsv('detailed')}
              >
                全日次詳細出力 (CSV)
              </button>
            </div>
          )}
        </div>
      </div>

      {error && <div className="att-alert att-alert--danger">{error}</div>}

      {/* 修正申請・承認履歴管理セクション */}
      <div className="attendance-section att-requests-section">
        <div className="att-requests-header">
          <h2 className="att-requests-section-title">
            {isAdmin ? '📋 修正申請の承認・履歴' : '📋 自分の修正申請・履歴'}
          </h2>
          <div className="att-filter-tabs">
            <button
              type="button"
              className={`att-filter-tab ${requestFilter === 'pending' ? 'att-filter-tab--active' : ''}`}
              onClick={() => setRequestFilter('pending')}
            >
              承認待ち ({correctionRequests.filter((r) => r.status === 'pending').length})
            </button>
            <button
              type="button"
              className={`att-filter-tab ${requestFilter === 'approved' ? 'att-filter-tab--active' : ''}`}
              onClick={() => setRequestFilter('approved')}
            >
              承認済み ({correctionRequests.filter((r) => r.status === 'approved').length})
            </button>
            <button
              type="button"
              className={`att-filter-tab ${requestFilter === 'rejected' ? 'att-filter-tab--active' : ''}`}
              onClick={() => setRequestFilter('rejected')}
            >
              却下済み ({correctionRequests.filter((r) => r.status === 'rejected').length})
            </button>
            <button
              type="button"
              className={`att-filter-tab ${requestFilter === 'all' ? 'att-filter-tab--active' : ''}`}
              onClick={() => setRequestFilter('all')}
            >
              すべて ({correctionRequests.length})
            </button>
          </div>
        </div>

        {correctionRequests.filter((r) => requestFilter === 'all' || r.status === requestFilter).length === 0 ? (
          <div className="att-empty" style={{ padding: '24px', background: '#f6f8fa', border: '1px solid #eaecef', borderRadius: '6px', textAlign: 'center', color: '#586069' }}>
            対象の修正申請はありません。
          </div>
        ) : (
          <div className="att-table-container">
            <table className="att-table">
              <thead>
                <tr>
                  <th>申請日</th>
                  <th>対象日</th>
                  {isAdmin && <th>申請者</th>}
                  <th>修正希望内容</th>
                  <th>申請理由</th>
                  <th>状態</th>
                  <th>承認/却下者・コメント</th>
                  <th style={{ minWidth: '100px' }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {correctionRequests
                  .filter((r) => requestFilter === 'all' || r.status === requestFilter)
                  .map((req) => (
                    <tr key={req.id}>
                      <td style={{ fontSize: '12px', color: '#586069' }}>
                        {req.created_at ? new Date(req.created_at).toLocaleDateString('ja-JP') : '-'}
                      </td>
                      <td style={{ fontWeight: '500' }}>{req.work_date || '-'}</td>
                      {isAdmin && (
                        <td>
                          <strong>{req.user_name}</strong>
                          {req.user_full_name && <span className="att-fullname"> ({req.user_full_name})</span>}
                        </td>
                      )}
                      <td>
                        <div style={{ fontSize: '12px' }}>
                          <span className="att-meta-label">出勤: </span>
                          {req.requested_check_in ? formatTime(req.requested_check_in) : '未打刻 (クリア)'}
                          <br />
                          <span className="att-meta-label">退勤: </span>
                          {req.requested_check_out ? formatTime(req.requested_check_out) : '未打刻 (クリア)'}
                        </div>
                      </td>
                      <td>
                        <div className="att-comment-text" style={{ maxWidth: '300px' }}>{req.reason}</div>
                      </td>
                      <td>
                        {req.status === 'pending' && <span className="att-corr-badge att-corr-badge--pending">承認待ち</span>}
                        {req.status === 'approved' && <span className="att-corr-badge att-corr-badge--approved">承認済み</span>}
                        {req.status === 'rejected' && <span className="att-corr-badge att-corr-badge--rejected">却下済み</span>}
                      </td>
                      <td>
                        {req.status !== 'pending' && (
                          <div style={{ fontSize: '12px' }}>
                            {req.approved_by_name && (
                              <div>
                                <span className="att-meta-label" style={{ fontWeight: '500' }}>対応者:</span> {req.approved_by_name}
                              </div>
                            )}
                            {req.approval_comment && (
                              <div className="att-comment-text" style={{ background: '#f1f8ff', color: '#0366d6', maxWidth: '300px', borderLeft: '3px solid #0366d6' }}>
                                {req.approval_comment}
                              </div>
                            )}
                          </div>
                        )}
                        {req.status === 'pending' && <span className="att-text--muted">-</span>}
                      </td>
                      <td>
                        {req.status === 'pending' ? (
                          isAdmin ? (
                            <div style={{ display: 'flex', gap: '4px' }}>
                              <button
                                type="button"
                                className="att-btn att-btn--small"
                                style={{ background: '#2ea44f' }}
                                onClick={() => handleOpenApprovalModal(req, 'approve')}
                              >
                                承認
                              </button>
                              <button
                                type="button"
                                className="att-btn att-btn--small"
                                style={{ background: '#d73a49' }}
                                onClick={() => handleOpenApprovalModal(req, 'reject')}
                              >
                                却下
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="att-btn att-btn--small"
                              style={{ background: '#959da5' }}
                              onClick={() => handleCancelRequest(req.id)}
                            >
                              取消
                            </button>
                          )
                        ) : (
                          <span className="att-text--muted">-</span>
                        )}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 管理者向け：全員のサマリー一覧 */}
      {isAdmin && (
        <div className="attendance-section">
          <div className="att-summary-header">
            <div className="att-summary-title-group">
              <h2>月次勤務サマリー</h2>
              <button
                type="button"
                className="att-btn att-btn--secondary att-payment-info-btn"
                onClick={() => setShowPaymentModal(true)}
                title="支払い情報を表示"
              >
                💳 支払い情報
              </button>
              <button
                type="button"
                className={`att-btn ${showEditLogPanel ? 'att-btn--primary' : 'att-btn--secondary'}`}
                onClick={() => setShowEditLogPanel((prev) => !prev)}
                title="当月の編集ログを表示"
              >
                📝 編集ログ
              </button>
            </div>
            <div className="att-summary-search">
              <input
                type="text"
                placeholder="従業員名・氏名で検索..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="attendance-page__search-input"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => setSearchQuery('')}
                  className="attendance-page__search-clear"
                  title="検索条件をクリア"
                >
                  ✕
                </button>
              )}
            </div>
          </div>
          {auth.token && <MonthlyCommentPanel token={auth.token} yearMonth={yearMonth} />}
          {loading && summaries.length === 0 ? (
            <div className="att-loading">読み込み中...</div>
          ) : summaries.length === 0 ? (
            <div className="att-empty">データが登録されていません。</div>
          ) : filteredSummaries.length === 0 ? (
            <div className="att-empty">該当する従業員が見つかりません。</div>
          ) : (
            <>
            <div className="att-summary-desktop">
              <div className="att-table-container">
                <table className="att-table">
                  <thead>
                    <tr>
                      <th>従業員名 (氏名)</th>
                      <th>所定</th>
                      <th>出勤</th>
                      <th>欠勤</th>
                      <th>不整合</th>
                      <th>未 / 要確認数</th>
                      <th>申請勤務時間(実時間)</th>
                      <th>総勤務時間(4月〜)</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredSummaries.map((summary) => {
                      const hasWorked =
                        (summary.working_days > 0) ||
                        (summary.total_requested_hours > 0) ||
                        (summary.total_working_hours > 0);
                      return (
                        <tr
                          key={summary.user_id}
                          className={`att-summary-tr ${selectedUser?.user_id === summary.user_id ? 'tr--selected' : ''}`}
                          onClick={() => handleViewDetail(summary)}
                        >
                          <td>
                            <strong>{summary.user_name}</strong>
                            {summary.full_name && (
                              <span className="att-fullname"> ({summary.full_name})</span>
                            )}
                          </td>
                          <td>{summary.prescribed_days}日</td>
                          <td>{summary.working_days}日</td>
                          <td>
                            <span className={summary.absence_days > 0 ? 'att-text--danger' : ''}>
                              {summary.absence_days}日
                            </span>
                          </td>
                          <td>
                            <span className={summary.incomplete_days > 0 ? 'att-text--warning' : ''}>
                              {summary.incomplete_days}件
                            </span>
                          </td>
                          <td>
                            <span className={summary.unacknowledged_alert_count > 0 ? 'att-text--danger' : ''}>
                              {summary.unacknowledged_alert_count} / {summary.alert_count}件
                            </span>
                          </td>
                          <td>{formatHours(summary.total_requested_hours)} ({formatHours(summary.total_working_hours)})</td>
                          <td>{formatHours(summary.yearly_working_hours)}</td>
                          <td>
                            <button
                              type="button"
                              className="att-btn att-btn--small att-btn--secondary"
                              onClick={(e) => handleOpenReportForUser(summary, e)}
                              disabled={!hasWorked}
                              title={
                                hasWorked
                                  ? '勤務時間報告書を表示・出力'
                                  : '当月の勤務実績がないため報告書を出力できません'
                              }
                            >
                              📄 報告書
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="att-mobile-summary-cards">
              {filteredSummaries.map((summary) => {
                const hasWorked =
                  (summary.working_days > 0) ||
                  (summary.total_requested_hours > 0) ||
                  (summary.total_working_hours > 0);
                return (
                  <div
                    key={summary.user_id}
                    className={`att-summary-card ${selectedUser?.user_id === summary.user_id ? 'att-summary-card--selected' : ''}`}
                    onClick={() => handleViewDetail(summary)}
                  >
                    <div className="att-summary-card__header">
                      <div className="att-summary-card__name">
                        <strong>{summary.user_name}</strong>
                        {summary.full_name && (
                          <span className="att-summary-card__fullname">{summary.full_name}</span>
                        )}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <button
                          type="button"
                          className="att-btn att-btn--small att-btn--secondary"
                          onClick={(e) => handleOpenReportForUser(summary, e)}
                          disabled={!hasWorked}
                          title={
                            hasWorked
                              ? '勤務時間報告書を表示・出力'
                              : '当月の勤務実績がないため報告書を出力できません'
                          }
                        >
                          📄 報告書
                        </button>
                        <span className="att-summary-card__arrow">›</span>
                      </div>
                    </div>
                  <div className="att-summary-card__stats">
                    <div className="att-summary-card__stat">
                      <span className="att-summary-card__stat-value">{summary.working_days}<small>/{summary.prescribed_days}</small></span>
                      <span className="att-summary-card__stat-label">出勤日</span>
                    </div>
                    <div className="att-summary-card__stat">
                      <span className="att-summary-card__stat-value">{formatHours(summary.total_requested_hours)} ({formatHours(summary.total_working_hours)})</span>
                      <span className="att-summary-card__stat-label">申請勤務時間(実時間)</span>
                    </div>
                    <div className="att-summary-card__stat">
                      <span className="att-summary-card__stat-value">{formatHours(summary.yearly_working_hours)}</span>
                      <span className="att-summary-card__stat-label">総勤務時間(4月〜)</span>
                    </div>
                  </div>
                  {(summary.absence_days > 0 || summary.incomplete_days > 0 || summary.alert_count > 0) && (
                    <div className="att-summary-card__alerts">
                      {summary.absence_days > 0 && (
                        <span className="att-badge att-badge--absence">欠勤 {summary.absence_days}</span>
                      )}
                      {summary.incomplete_days > 0 && (
                        <span className="att-badge att-badge--incomplete">不整合 {summary.incomplete_days}</span>
                      )}
                      {summary.unacknowledged_alert_count > 0 ? (
                        <span className="att-badge att-badge--warning">要確認 {summary.unacknowledged_alert_count} / {summary.alert_count}</span>
                      ) : summary.alert_count > 0 ? (
                        <span className="att-badge att-badge--success">要確認 {summary.unacknowledged_alert_count} / {summary.alert_count}</span>
                      ) : null}
                    </div>
                  )}
                </div>
              );
            })}
            </div>
            </>
          )}
        </div>
      )}

      {/* 詳細カレンダー表示（管理者：選択したユーザー / 一般：ログインしている自分） */}
      {(selectedUser || !isAdmin) && (
        <div className="attendance-section">
          <h2>
            {isAdmin
              ? `【${selectedUser?.user_name}】`
              : `【${auth.user?.name}】`}
            日別勤怠詳細 ({yearMonth})
          </h2>

          {/* ロック状態表示とコントロール（管理者のみ） */}
          {!detailLoading && detailData && isAdmin && (
            <div className="att-lock-control-container">
              <div className={`att-lock-badge ${detailData.is_locked ? 'att-lock-badge--locked' : ''}`}>
                {detailData.is_locked ? '🔒 締め済み（ロック中）' : '🔓 未締め（編集可能）'}
              </div>
              <button
                type="button"
                className={`att-lock-btn ${detailData.is_locked ? 'att-lock-btn--unlock' : 'att-lock-btn--lock'}`}
                onClick={handleLockToggle}
                disabled={lockLoading}
              >
                {lockLoading
                  ? '処理中...'
                  : detailData.is_locked
                    ? '締めを解除'
                    : '月を締める'}
              </button>
            </div>
          )}

          {detailLoading && !detailData && <div className="att-loading">詳細の読み込み中...</div>}
          {detailError && <div className="att-alert att-alert--danger">{detailError}</div>}

          {detailData && (
            <div>
              {/* 一般ユーザー用のインジケーター（簡易サマリー表示） */}
              {!isAdmin && detailData.summary && (
                <div className="att-user-summary-card">
                  <div className="att-user-summary-card__item">
                    <span className="label">所定日数</span>
                    <span className="value">{detailData.summary.prescribed_days}日</span>
                  </div>
                  <div className="att-user-summary-card__item">
                    <span className="label">出勤日数</span>
                    <span className="value">{detailData.summary.working_days}日</span>
                  </div>
                  <div className="att-user-summary-card__item">
                    <span className="label">申請勤務時間(実時間)</span>
                    <span className="value">{formatHours(detailData.summary.total_requested_hours)} ({formatHours(detailData.summary.total_working_hours)})</span>
                  </div>
                  <div className="att-user-summary-card__item">
                    <span className="label">総勤務時間(4月〜)</span>
                    <span className="value">{formatHours(detailData.summary.yearly_working_hours)}</span>
                  </div>
                  <div className="att-user-summary-card__item">
                    <span className="label">非整合打刻</span>
                    <span className="value">{detailData.summary.incomplete_days}回</span>
                  </div>
                </div>
              )}

              <div className="att-detail-desktop">
                <div className="att-table-container">
                  <table className="att-table">
                    <thead>
                      <tr>
                        <th>日付</th>
                        <th>シフト予定</th>
                        <th>出勤(打刻)</th>
                        <th>退勤(打刻)</th>
                        <th>勤務時間</th>
                        <th>状態</th>
                        <th>打刻元</th>
                        <th>超過理由</th>
                        <th>備考</th>
                        <th style={{ minWidth: '180px' }}>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {renderDetailDays(detailData.days)}
                    </tbody>
                  </table>
                </div>
              </div>
              <div className="att-mobile-cards">
                {renderMobileDetailCards(detailData.days)}
              </div>
            </div>
          )}
        </div>
      )}

      {/* 月次編集ログパネル表示 */}
      {showEditLogPanel && auth.token && (
        <MonthlyEditLogPanel
          token={auth.token}
          yearMonth={yearMonth}
          userId={selectedUser ? selectedUser.user_id : (isAdmin ? undefined : auth.user?.id)}
          targetUserName={selectedUser ? selectedUser.user_name : (!isAdmin ? auth.user?.name : undefined)}
          onClose={() => setShowEditLogPanel(false)}
        />
      )}

      {/* 修正申請作成モーダル */}
      {showRequestModal && (() => {
        const diff = getRequestDiff();
        return (
          <div className="att-modal" onClick={() => setShowRequestModal(false)}>
            <div className="att-modal__content att-modal__content--wide" onClick={(e) => e.stopPropagation()}>
              <h3 className="att-modal__title">
                {isAdmin ? '勤怠の修正 (管理者)' : '打刻修正申請'}
              </h3>
              
              <div className="att-form-group">
                <label>対象日</label>
                <input type="text" value={requestFormData.workDate} disabled style={{ backgroundColor: '#f6f8fa', cursor: 'not-allowed' }} />
              </div>

              {/* 管理者の場合：編集モード選択 */}
              {isAdmin && (
                <div className="att-form-group" style={{ marginBottom: '16px' }}>
                  <label style={{ fontWeight: 'bold', display: 'block', marginBottom: '8px' }}>修正対象の選択</label>
                  <div style={{ display: 'flex', gap: '20px' }}>
                    <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer' }}>
                      <input
                        type="radio"
                        name="editMode"
                        value="punch"
                        checked={editMode === 'punch'}
                        onChange={() => handleEditModeChange('punch')}
                        style={{ width: '16px', height: '16px' }}
                      />
                      <span>打刻（実時刻）を修正（勤務時間は自動計算）</span>
                    </label>
                    <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer' }}>
                      <input
                        type="radio"
                        name="editMode"
                        value="work"
                        checked={editMode === 'work'}
                        onChange={() => handleEditModeChange('work')}
                        style={{ width: '16px', height: '16px' }}
                      />
                      <span>勤務時間（丸め後）を手動で直接指定</span>
                    </label>
                  </div>
                </div>
              )}

              {/* 修正前の情報 */}
              <div className="att-section-box">
                <h4 className="att-section-box__title">
                  {isAdmin ? '実際の打刻時間（操作不可）' : '修正前の打刻明細'}
                </h4>
                <div className="att-section-box__grid">
                  <div className="att-section-box__grid-item">
                    <span className="att-meta-label">出勤:</span>
                    <span className="att-meta-val">{diff.origInStr}</span>
                  </div>
                  <div className="att-section-box__grid-item">
                    <span className="att-meta-label">退勤:</span>
                    <span className="att-meta-val">{diff.origOutStr}</span>
                  </div>
                  <div className="att-section-box__grid-item">
                    <span className="att-meta-label">勤務時間:</span>
                    <span className="att-meta-val">{formatHours(diff.origHours)}</span>
                  </div>
                </div>
              </div>

              {/* 管理者の場合：自動計算に戻すチェックボックス（勤務時間修正モードのみ） */}
              {isAdmin && editMode === 'work' && (
                <div className="att-form-group" style={{ marginTop: '16px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <input
                    type="checkbox"
                    id="reset-to-auto-calc"
                    checked={resetToAuto}
                    onChange={(e) => setResetToAuto(e.target.checked)}
                    style={{ width: '16px', height: '16px', cursor: 'pointer' }}
                  />
                  <label htmlFor="reset-to-auto-calc" style={{ cursor: 'pointer', fontWeight: 'bold' }}>
                    自動計算に戻す（手動設定をクリアし、打刻丸め時間に戻す）
                  </label>
                </div>
              )}

              {/* 修正後の希望入力 */}
              <div className="att-section-box" style={{ marginTop: '16px' }}>
                <h4 className="att-section-box__title">
                  {isAdmin 
                    ? (editMode === 'work' ? '修正後の勤務時間（ローカル時刻）' : '修正後の打刻時間（ローカル時刻）')
                    : '修正後の希望時間（ローカル時刻）'}
                </h4>
                
                <div className="att-form-group">
                  <label className="att-sub-label">
                    {isAdmin 
                      ? (editMode === 'work' ? '勤務出勤日時' : '出勤打刻日時') 
                      : '出勤希望日時'}
                  </label>
                  <div className="att-datetime-picker-row">
                    <input
                      type="date"
                      value={requestFormData.requestedCheckInDate}
                      onChange={(e) =>
                        setRequestFormData({ ...requestFormData, requestedCheckInDate: e.target.value })
                      }
                      className="att-date-input"
                      disabled={isAdmin && editMode === 'work' && resetToAuto}
                    />
                    {(() => {
                      const roundTo5 = isAdmin && editMode === 'work';
                      const { hour, minute } = parseTimeStr(requestFormData.requestedCheckInTime, roundTo5);
                      return (
                        <div className="att-time-select-pair" style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
                          <select
                            value={hour}
                            onChange={(e) => {
                              const newTime = makeTimeStr(e.target.value, minute);
                              setRequestFormData({ ...requestFormData, requestedCheckInTime: newTime });
                            }}
                            className="att-time-select"
                            disabled={isAdmin && editMode === 'work' && resetToAuto}
                            style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                          >
                            <option value="">時</option>
                            {Array.from({ length: 24 }).map((_, i) => {
                              const hStr = String(i).padStart(2, '0');
                              return <option key={hStr} value={hStr}>{hStr}</option>;
                            })}
                          </select>
                          <span>:</span>
                          <select
                            value={minute}
                            onChange={(e) => {
                              const newTime = makeTimeStr(hour, e.target.value);
                              setRequestFormData({ ...requestFormData, requestedCheckInTime: newTime });
                            }}
                            className="att-time-select"
                            disabled={isAdmin && editMode === 'work' && resetToAuto}
                            style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                          >
                            <option value="">分</option>
                            {Array.from({ length: roundTo5 ? 12 : 60 }).map((_, i) => {
                              const mStr = String(i * (roundTo5 ? 5 : 1)).padStart(2, '0');
                              return <option key={mStr} value={mStr}>{mStr}</option>;
                            })}
                          </select>
                        </div>
                      );
                    })()}
                    {/* クリアボタン削除 */}
                    <button
                      type="button"
                      className="att-btn att-btn--link"
                      onClick={() => {
                        const targetVal = (isAdmin && editMode === 'work') ? requestFormData.calculatedCheckIn : requestFormData.originalCheckIn;
                        const localIn = toLocalValues(targetVal, requestFormData.workDate);
                        setRequestFormData(prev => ({
                          ...prev,
                          requestedCheckInDate: localIn.date,
                          requestedCheckInTime: localIn.time,
                        }));
                      }}
                      title="修正前の時刻に戻す"
                      disabled={isAdmin && editMode === 'work' && resetToAuto}
                    >
                      リセット
                    </button>
                  </div>
                </div>

                <div className="att-form-group" style={{ marginTop: '12px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '4px', flexWrap: 'wrap' }}>
                    <label className="att-sub-label" style={{ marginBottom: 0 }}>
                      {isAdmin 
                        ? (editMode === 'work' ? '勤務退勤日時' : '退勤打刻日時') 
                        : '退勤希望日時'}
                    </label>
                    {requestFormData.requestedCheckInDate && requestFormData.requestedCheckOutDate && requestFormData.requestedCheckInDate !== requestFormData.requestedCheckOutDate && (
                      <span style={{ backgroundColor: '#fff3cd', color: '#856404', border: '1px solid #ffeeba', padding: '1px 6px', borderRadius: '4px', fontSize: '11px', fontWeight: 'bold' }}>
                        ⚠️ 日跨ぎ ({requestFormData.requestedCheckOutDate})
                      </span>
                    )}
                    {requestFormData.requestedCheckInDate && requestFormData.requestedCheckOutDate && requestFormData.requestedCheckInDate !== requestFormData.requestedCheckOutDate && (
                      <button
                        type="button"
                        className="att-btn att-btn--link"
                        style={{ fontSize: '11px', padding: 0 }}
                        onClick={() => setRequestFormData(prev => ({ ...prev, requestedCheckOutDate: prev.requestedCheckInDate }))}
                        disabled={isAdmin && editMode === 'work' && resetToAuto}
                      >
                        出勤日と同日にする
                      </button>
                    )}
                  </div>
                  <div className="att-datetime-picker-row">
                    <input
                      type="date"
                      value={requestFormData.requestedCheckOutDate}
                      onChange={(e) =>
                        setRequestFormData({ ...requestFormData, requestedCheckOutDate: e.target.value })
                      }
                      className="att-date-input"
                      disabled={isAdmin && editMode === 'work' && resetToAuto}
                    />
                    {(() => {
                      const roundTo5 = isAdmin && editMode === 'work';
                      const { hour, minute } = parseTimeStr(requestFormData.requestedCheckOutTime, roundTo5);
                      return (
                        <div className="att-time-select-pair" style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
                          <select
                            value={hour}
                            onChange={(e) => {
                              const newTime = makeTimeStr(e.target.value, minute);
                              setRequestFormData({ ...requestFormData, requestedCheckOutTime: newTime });
                            }}
                            className="att-time-select"
                            disabled={isAdmin && editMode === 'work' && resetToAuto}
                            style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                          >
                            <option value="">時</option>
                            {Array.from({ length: 24 }).map((_, i) => {
                              const hStr = String(i).padStart(2, '0');
                              return <option key={hStr} value={hStr}>{hStr}</option>;
                            })}
                          </select>
                          <span>:</span>
                          <select
                            value={minute}
                            onChange={(e) => {
                              const newTime = makeTimeStr(hour, e.target.value);
                              setRequestFormData({ ...requestFormData, requestedCheckOutTime: newTime });
                            }}
                            className="att-time-select"
                            disabled={isAdmin && editMode === 'work' && resetToAuto}
                            style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                          >
                            <option value="">分</option>
                            {Array.from({ length: roundTo5 ? 12 : 60 }).map((_, i) => {
                              const mStr = String(i * (roundTo5 ? 5 : 1)).padStart(2, '0');
                              return <option key={mStr} value={mStr}>{mStr}</option>;
                            })}
                          </select>
                        </div>
                      );
                    })()}
                    {/* クリアボタン削除 */}
                    <button
                      type="button"
                      className="att-btn att-btn--link"
                      onClick={() => {
                        const targetVal = (isAdmin && editMode === 'work') ? requestFormData.calculatedCheckOut : requestFormData.originalCheckOut;
                        const localOut = toLocalValues(targetVal, requestFormData.workDate);
                        setRequestFormData(prev => ({
                          ...prev,
                          requestedCheckOutDate: localOut.date,
                          requestedCheckOutTime: localOut.time,
                        }));
                      }}
                      title="修正前の時刻に戻す"
                      disabled={isAdmin && editMode === 'work' && resetToAuto}
                    >
                      リセット
                    </button>
                  </div>
                </div>
              </div>

              {/* 差分比較プレビュー */}
              <div className="att-section-box att-section-box--preview" style={{ marginTop: '16px' }}>
                <h4 className="att-section-box__title">
                  {isAdmin ? '修正内容プレビュー・差分' : '申請内容プレビュー・差分'}
                </h4>
                {resetToAuto ? (
                  <div className="att-preview-rows">
                    <div className="att-preview-row">
                      <span className="att-preview-label" style={{ fontWeight: 'bold', color: '#0366d6' }}>
                        💡 自動計算（打刻丸め時間）に差し戻します。保存すると、手動設定された勤務時間がクリアされます。
                      </span>
                    </div>
                  </div>
                ) : (
                  <div className="att-preview-rows">
                    <div className="att-preview-row">
                      <span className="att-preview-label">
                        {isAdmin 
                          ? (editMode === 'work' ? '修正後勤務時刻：' : '修正後打刻時刻：') 
                          : '修正希望時刻：'}
                      </span>
                      <span className="att-preview-val">
                        {diff.reqInStr} 〜 {diff.reqOutStr}
                      </span>
                    </div>
                    <div className="att-preview-row">
                      <span className="att-preview-label">総勤務時間：</span>
                      <span className="att-preview-val" style={{ fontWeight: 'bold' }}>
                        {formatHours(diff.reqHours)}
                        <span className={`att-diff-badge ${diff.hoursDiff > 0 ? 'att-diff-badge--plus' : diff.hoursDiff < 0 ? 'att-diff-badge--minus' : 'att-diff-badge--zero'}`}>
                          {diff.hoursDiff > 0 ? `+${formatHours(diff.hoursDiff)}` : diff.hoursDiff < 0 ? formatHours(diff.hoursDiff) : '±0:00'}
                        </span>
                      </span>
                    </div>
                    {diff.isIncomplete && (
                      <div className="att-preview-warning">
                        ⚠️ 出勤または退勤が空欄のため、不整合打刻（勤務時間0h）として処理されます。
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="att-form-group" style={{ marginTop: '16px' }}>
                <label>
                  {isAdmin ? '修正理由（変更ログに記録されます、任意）' : (
                    <>
                      修正理由 <span style={{ color: '#d73a49', fontWeight: 'bold' }}>*必須</span>
                    </>
                  )}
                </label>
                <textarea
                  value={requestFormData.reason}
                  onChange={(e) =>
                    setRequestFormData({ ...requestFormData, reason: e.target.value })
                  }
                  placeholder={isAdmin ? "勤務時間を直接修正する理由を入力してください" : "修正が必要な理由を入力してください（必須）"}
                />
              </div>
              <div className="att-form-group" style={{ marginTop: '12px' }}>
                <label style={{ fontWeight: 'bold' }}>備考 (報告書PDF等に反映)</label>
                <input
                  type="text"
                  value={requestFormData.remarks}
                  onChange={(e) =>
                    setRequestFormData({ ...requestFormData, remarks: e.target.value })
                  }
                  placeholder="備考を入力してください"
                  style={{ width: '100%', padding: '8px', borderRadius: '4px', border: '1px solid #d1d5db', marginTop: '4px' }}
                />
              </div>
              <div className="att-modal__buttons">
                <button
                  type="button"
                  className="att-btn att-btn--secondary"
                  onClick={() => setShowRequestModal(false)}
                >
                  キャンセル
                </button>
                <button
                  type="button"
                  className="att-btn att-btn--primary"
                  onClick={handleSubmitRequest}
                >
                  {isAdmin ? '保存する' : '申請する'}
                </button>
              </div>
            </div>
          </div>
        );
      })()}

      {/* 承認/却下モーダル */}
      {showApprovalModal && (() => {
        const diff = getApprovalDiff(selectedRequestForApproval);
        return (
          <div className="att-modal" onClick={() => {
            setShowApprovalModal(false);
            setSelectedRequestForApproval(null);
          }}>
            <div className="att-modal__content att-modal__content--wide" onClick={(e) => e.stopPropagation()}>
              <h3 className="att-modal__title">
                {approvalFormData.action === 'approve' ? '申請を承認' : '申請を却下'}
              </h3>

              {selectedRequestForApproval && (
                <div style={{ marginBottom: '20px' }}>
                  {/* 対象者・対象日情報 */}
                  <div className="att-section-box" style={{ marginBottom: '16px' }}>
                    <div className="att-preview-rows">
                      <div className="att-preview-row">
                        <span className="att-preview-label">申請者:</span>
                        <span className="att-preview-val" style={{ fontWeight: 'bold' }}>
                          {selectedRequestForApproval.user_full_name || selectedRequestForApproval.user_name || '未設定'}
                        </span>
                      </div>
                      <div className="att-preview-row">
                        <span className="att-preview-label">対象日:</span>
                        <span className="att-preview-val">{selectedRequestForApproval.work_date}</span>
                      </div>
                      <div className="att-preview-row">
                        <span className="att-preview-label">申請理由:</span>
                        <span className="att-preview-val">{selectedRequestForApproval.reason}</span>
                      </div>
                    </div>
                  </div>

                  {/* 修正前後の比較プレビュー */}
                  <div className="att-approval-grid" style={{ marginBottom: '16px' }}>
                    
                    {/* 修正前 */}
                    <div className="att-section-box">
                      <h4 className="att-section-box__title" style={{ color: '#586069' }}>修正前の打刻明細</h4>
                      <div className="att-preview-rows">
                        <div className="att-preview-row">
                          <span className="att-preview-label" style={{ width: '45px' }}>出勤:</span>
                          <span className="att-preview-val">{diff.origInStr}</span>
                        </div>
                        <div className="att-preview-row">
                          <span className="att-preview-label" style={{ width: '45px' }}>退勤:</span>
                          <span className="att-preview-val">{diff.origOutStr}</span>
                        </div>
                        <div className="att-preview-row">
                          <span className="att-preview-label" style={{ width: '45px' }}>時間:</span>
                          <span className="att-preview-val" style={{ fontWeight: 'bold' }}>{formatHours(diff.origHours)}</span>
                        </div>
                      </div>
                    </div>

                    <div style={{ fontSize: '20px', color: '#888' }}>➔</div>

                    {/* 修正後 */}
                    <div className="att-section-box" style={{ borderColor: '#2188ff', backgroundColor: '#f1f8ff' }}>
                      <h4 className="att-section-box__title" style={{ color: '#0366d6', borderLeftColor: '#2188ff' }}>修正希望時刻</h4>
                      <div className="att-preview-rows">
                        <div className="att-preview-row">
                          <span className="att-preview-label" style={{ width: '45px' }}>出勤:</span>
                          <span className="att-preview-val" style={{ color: '#24292e', fontWeight: '500' }}>{diff.reqInStr}</span>
                        </div>
                        <div className="att-preview-row">
                          <span className="att-preview-label" style={{ width: '45px' }}>退勤:</span>
                          <span className="att-preview-val" style={{ color: '#24292e', fontWeight: '500' }}>{diff.reqOutStr}</span>
                        </div>
                        <div className="att-preview-row">
                          <span className="att-preview-label" style={{ width: '45px' }}>時間:</span>
                          <span className="att-preview-val" style={{ fontWeight: 'bold' }}>
                            {formatHours(diff.reqHours)}
                            <span className={`att-diff-badge ${diff.hoursDiff > 0 ? 'att-diff-badge--plus' : diff.hoursDiff < 0 ? 'att-diff-badge--minus' : 'att-diff-badge--zero'}`} style={{ marginLeft: '8px' }}>
                              {diff.hoursDiff > 0 ? `+${formatHours(diff.hoursDiff)}` : diff.hoursDiff < 0 ? formatHours(diff.hoursDiff) : '±0:00'}
                            </span>
                          </span>
                        </div>
                      </div>
                    </div>

                  </div>
                </div>
              )}

              <div className="att-form-group">
                <label>
                  コメント
                  {approvalFormData.action === 'reject' && (
                    <span style={{ color: '#d73a49' }}> *必須</span>
                  )}
                </label>
                <textarea
                  value={approvalFormData.comment}
                  onChange={(e) =>
                    setApprovalFormData({ ...approvalFormData, comment: e.target.value })
                  }
                  placeholder={
                    approvalFormData.action === 'approve'
                      ? 'コメント（任意）'
                      : '却下理由を入力してください（必須）'
                  }
                />
              </div>
              <div className="att-modal__buttons">
                <button
                  type="button"
                  className="att-btn att-btn--secondary"
                  onClick={() => {
                    setShowApprovalModal(false);
                    setSelectedRequestForApproval(null);
                  }}
                >
                  キャンセル
                </button>
                <button
                  type="button"
                  className="att-btn att-btn--primary"
                  onClick={handleSubmitApproval}
                >
                  {approvalFormData.action === 'approve' ? '承認する' : '却下する'}
                </button>
              </div>
            </div>
          </div>
        );
      })()}

      {/* 変更履歴モーダル */}
      {showHistoryModal && (
        <div className="att-modal" onClick={() => setShowHistoryModal(false)}>
          <div className="att-modal__content att-modal__content--wide" onClick={(e) => e.stopPropagation()}>
            <h3 className="att-modal__title">変更履歴 ({historyWorkDate})</h3>
            
            {historyLoading && <div className="att-loading">履歴の読み込み中...</div>}
            {historyError && <div className="att-alert att-alert--danger">{historyError}</div>}
            
            {!historyLoading && !historyError && historyData.length === 0 && (
              <div className="att-empty" style={{ padding: '24px', background: '#f6f8fa', border: '1px solid #eaecef', borderRadius: '6px', textAlign: 'center', color: '#586069' }}>
                変更履歴はありません。
              </div>
            )}
            
            {!historyLoading && !historyError && historyData.length > 0 && (
              <div className="att-history-timeline">
                {historyData.map((entry) => {
                  const beforeStart = entry.before.check_in || entry.before.work_start;
                  const beforeEnd = entry.before.check_out || entry.before.work_end;
                  const afterStart = entry.after.check_in || entry.after.work_start;
                  const afterEnd = entry.after.check_out || entry.after.work_end;

                  return (
                    <div key={entry.id} className="att-history-item" style={{ borderBottom: '1px solid #eaecef', padding: '12px 0' }}>
                      <div className="att-history-meta" style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '8px', fontSize: '12px', color: '#586069' }}>
                        <span className="att-history-date">
                          {formatDateTime(entry.changed_at)}
                        </span>
                        <span className={`att-history-role att-history-role--${entry.actor_role}`}>
                          {entry.actor_role === 'admin' ? '管理者' : '従業員'} (ID: {entry.actor_user_id})
                        </span>
                      </div>
                      <div className="att-history-comparison" style={{ display: 'flex', flexDirection: 'column', gap: '4px', background: '#f6f8fa', padding: '8px', borderRadius: '4px', marginBottom: '8px' }}>
                        <div className="att-history-state">
                          <span className="att-meta-label" style={{ color: '#586069' }}>前：</span>
                          <span style={{ color: '#586069' }}>
                            {beforeStart ? formatTime(beforeStart) : '未打刻'} 〜{' '}
                            {beforeEnd ? formatTime(beforeEnd) : '未打刻'}
                          </span>
                        </div>
                        <div className="att-history-state">
                          <span className="att-meta-label" style={{ color: '#0366d6' }}>後：</span>
                          <span style={{ fontWeight: 'bold' }}>
                            {afterStart ? formatTime(afterStart) : '未打刻'} 〜{' '}
                            {afterEnd ? formatTime(afterEnd) : '未打刻'}
                          </span>
                        </div>
                      </div>
                      {entry.reason && (
                        <div className="att-history-reason" style={{ fontSize: '13px', background: '#f9f9f9', padding: '8px', borderLeft: '3px solid #0366d6', borderRadius: '0 4px 4px 0' }}>
                          <strong>理由：</strong>
                          <span>{entry.reason}</span>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="att-modal__buttons" style={{ marginTop: '20px' }}>
              <button
                type="button"
                className="att-btn att-btn--secondary"
                onClick={() => setShowHistoryModal(false)}
              >
                閉じる
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 勤怠レコード手動追加モーダル (管理者用) */}
      {showAddModal && (
        <div className="att-modal" onClick={() => setShowAddModal(false)}>
          <div className="att-modal__content att-modal__content--wide" onClick={(e) => e.stopPropagation()}>
            <h3 className="att-modal__title">勤怠手動追加</h3>

            <div className="att-form-group">
              <label>対象日</label>
              <input type="text" value={addFormData.workDate} disabled style={{ backgroundColor: '#f6f8fa', cursor: 'not-allowed' }} />
            </div>

            {/* 追加モード選択 */}
            <div className="att-form-group" style={{ marginBottom: '16px' }}>
              <label style={{ fontWeight: 'bold', display: 'block', marginBottom: '8px' }}>追加対象の選択</label>
              <div style={{ display: 'flex', gap: '20px' }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer' }}>
                  <input
                    type="radio"
                    name="addEditMode"
                    value="punch"
                    checked={addEditMode === 'punch'}
                    onChange={() => setAddEditMode('punch')}
                    style={{ width: '16px', height: '16px' }}
                  />
                  <span>打刻（実時刻）を追加（勤務時間は自動計算）</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer' }}>
                  <input
                    type="radio"
                    name="addEditMode"
                    value="work"
                    checked={addEditMode === 'work'}
                    onChange={() => setAddEditMode('work')}
                    style={{ width: '16px', height: '16px' }}
                  />
                  <span>勤務時間（丸め後）を手動で直接指定</span>
                </label>
              </div>
            </div>

            <div className="att-section-box" style={{ marginTop: '16px' }}>
              <h4 className="att-section-box__title">
                {addEditMode === 'work' ? '勤務時刻（ローカル時刻）' : '打刻時刻（ローカル時刻）'}
              </h4>
              
              <div className="att-form-group">
                <label className="att-sub-label">
                  {addEditMode === 'work' ? '勤務出勤日時' : '出勤打刻日時'}
                </label>
                <div className="att-datetime-picker-row">
                  <input
                    type="date"
                    value={addFormData.checkInDate}
                    onChange={(e) =>
                      setAddFormData({ ...addFormData, checkInDate: e.target.value })
                    }
                    className="att-date-input"
                  />
                  {(() => {
                    const roundTo5 = addEditMode === 'work';
                    const { hour, minute } = parseTimeStr(addFormData.checkInTime, roundTo5);
                    return (
                      <div className="att-time-select-pair" style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
                        <select
                          value={hour}
                          onChange={(e) => {
                            const newTime = makeTimeStr(e.target.value, minute);
                            setAddFormData({ ...addFormData, checkInTime: newTime });
                          }}
                          className="att-time-select"
                          style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                        >
                          <option value="">時</option>
                          {Array.from({ length: 24 }).map((_, i) => {
                            const hStr = String(i).padStart(2, '0');
                            return <option key={hStr} value={hStr}>{hStr}</option>;
                          })}
                        </select>
                        <span>:</span>
                        <select
                          value={minute}
                          onChange={(e) => {
                            const newTime = makeTimeStr(hour, e.target.value);
                            setAddFormData({ ...addFormData, checkInTime: newTime });
                          }}
                          className="att-time-select"
                          style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                        >
                          <option value="">分</option>
                          {Array.from({ length: roundTo5 ? 12 : 60 }).map((_, i) => {
                            const mStr = String(i * (roundTo5 ? 5 : 1)).padStart(2, '0');
                            return <option key={mStr} value={mStr}>{mStr}</option>;
                          })}
                        </select>
                      </div>
                    );
                  })()}
                  <button
                    type="button"
                    className="att-btn att-btn--link-danger"
                    onClick={() =>
                      setAddFormData({ ...addFormData, checkInDate: '', checkInTime: '' })
                    }
                    title="出勤日時をクリア"
                  >
                    クリア
                  </button>
                </div>
              </div>

              <div className="att-form-group" style={{ marginTop: '12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '4px', flexWrap: 'wrap' }}>
                  <label className="att-sub-label" style={{ marginBottom: 0 }}>
                    {addEditMode === 'work' ? '勤務退勤日時' : '退勤打刻日時'}
                  </label>
                  {addFormData.checkInDate && addFormData.checkOutDate && addFormData.checkInDate !== addFormData.checkOutDate && (
                    <span style={{ backgroundColor: '#fff3cd', color: '#856404', border: '1px solid #ffeeba', padding: '1px 6px', borderRadius: '4px', fontSize: '11px', fontWeight: 'bold' }}>
                      ⚠️ 日跨ぎ ({addFormData.checkOutDate})
                    </span>
                  )}
                  {addFormData.checkInDate && addFormData.checkOutDate && addFormData.checkInDate !== addFormData.checkOutDate && (
                    <button
                      type="button"
                      className="att-btn att-btn--link"
                      style={{ fontSize: '11px', padding: 0 }}
                      onClick={() => setAddFormData(prev => ({ ...prev, checkOutDate: prev.checkInDate }))}
                    >
                      出勤日と同日にする
                    </button>
                  )}
                </div>
                <div className="att-datetime-picker-row">
                  <input
                    type="date"
                    value={addFormData.checkOutDate}
                    onChange={(e) =>
                      setAddFormData({ ...addFormData, checkOutDate: e.target.value })
                    }
                    className="att-date-input"
                  />
                  {(() => {
                    const roundTo5 = addEditMode === 'work';
                    const { hour, minute } = parseTimeStr(addFormData.checkOutTime, roundTo5);
                    return (
                      <div className="att-time-select-pair" style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
                        <select
                          value={hour}
                          onChange={(e) => {
                            const newTime = makeTimeStr(e.target.value, minute);
                            setAddFormData({ ...addFormData, checkOutTime: newTime });
                          }}
                          className="att-time-select"
                          style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                        >
                          <option value="">時</option>
                          {Array.from({ length: 24 }).map((_, i) => {
                            const hStr = String(i).padStart(2, '0');
                            return <option key={hStr} value={hStr}>{hStr}</option>;
                          })}
                        </select>
                        <span>:</span>
                        <select
                          value={minute}
                          onChange={(e) => {
                            const newTime = makeTimeStr(hour, e.target.value);
                            setAddFormData({ ...addFormData, checkOutTime: newTime });
                          }}
                          className="att-time-select"
                          style={{ padding: '6px 8px', borderRadius: '4px', border: '1px solid #d1d5db' }}
                        >
                          <option value="">分</option>
                          {Array.from({ length: roundTo5 ? 12 : 60 }).map((_, i) => {
                            const mStr = String(i * (roundTo5 ? 5 : 1)).padStart(2, '0');
                            return <option key={mStr} value={mStr}>{mStr}</option>;
                          })}
                        </select>
                      </div>
                    );
                  })()}
                  <button
                    type="button"
                    className="att-btn att-btn--link-danger"
                    onClick={() =>
                      setAddFormData({ ...addFormData, checkOutDate: '', checkOutTime: '' })
                    }
                    title="退勤日時をクリア"
                  >
                    クリア
                  </button>
                </div>
              </div>
            </div>

            <div className="att-form-group" style={{ marginTop: '16px' }}>
              <label>
                追加理由（任意）
              </label>
              <textarea
                value={addFormData.reason}
                onChange={(e) =>
                  setAddFormData({ ...addFormData, reason: e.target.value })
                }
                placeholder="手動で勤怠を追加する理由を入力してください"
              />
            </div>

            <div className="att-modal__buttons">
              <button
                type="button"
                className="att-btn att-btn--secondary"
                onClick={() => setShowAddModal(false)}
              >
                キャンセル
              </button>
              <button
                type="button"
                className="att-btn att-btn--primary"
                onClick={handleSubmitAdd}
              >
                追加する
              </button>
            </div>
          </div>
        </div>
      )}

      {showImportModal && (
        <div className="att-modal">
          <div className="att-modal__content" style={{ maxWidth: '600px', background: '#ffffff' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.2rem', borderBottom: '1px solid #e2e8f0', paddingBottom: '12px' }}>
              <h3 style={{ margin: 0, fontSize: '1.2rem', fontWeight: '700', color: '#1e293b' }}>勤務時間報告書 CSV インポート</h3>
              <button
                type="button"
                onClick={() => {
                  setShowImportModal(false);
                  setImportFile(null);
                  setImportResult(null);
                  setImportError(null);
                }}
                style={{ background: 'none', border: 'none', fontSize: '1.2rem', cursor: 'pointer', color: '#64748b' }}
              >
                ✕
              </button>
            </div>
            <div className="att-modal__body" style={{ padding: '0 0 1rem 0' }}>
              <p style={{ fontSize: '0.9rem', color: '#4b5563', marginBottom: '1.2rem', lineHeight: 1.5 }}>
                『勤務時間報告書』形式の CSV ファイルを選択してアップロードしてください。<br />
                氏名のスペースは自動的に除去され、同日の重複データは最新の出退勤打刻で上書き更新されます。
              </p>

              <div style={{ marginBottom: '1.2rem' }}>
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => {
                    const file = e.target.files?.[0] || null;
                    setImportFile(file);
                    setImportResult(null);
                    setImportError(null);
                  }}
                  style={{ width: '100%', padding: '8px', border: '1px solid #d1d5db', borderRadius: '6px', boxSizing: 'border-box' }}
                />
              </div>

              {importError && (
                <div className="att-alert att-alert--danger" style={{ marginBottom: '1rem' }}>
                  {importError}
                </div>
              )}

              {importResult && (
                <div style={{ background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: '8px', padding: '1rem', marginBottom: '1rem' }}>
                  <h4 style={{ margin: '0 0 0.5rem 0', color: '#1e293b' }}>🎉 インポート処理結果</h4>
                  <ul style={{ margin: 0, paddingLeft: '1.2rem', fontSize: '0.9rem', color: '#334155' }}>
                    <li>読み込み総行数: <strong>{importResult.total_rows}</strong> 件</li>
                    <li>反映成功件数: <strong>{importResult.imported_count}</strong> 件 (新規: {importResult.created_count} 件 / 上書き: {importResult.updated_count} 件)</li>
                  </ul>

                  {importResult.unmatched_names.length > 0 && (
                    <div style={{ marginTop: '1rem', paddingTop: '0.8rem', borderTop: '1px dashed #cbd5e1' }}>
                      <strong style={{ color: '#dc2626', fontSize: '0.9rem' }}>
                        ⚠️ 登録アカウント（User.full_name）に見つからなかった氏名 ({importResult.unmatched_names.length}名):
                      </strong>
                      <div style={{ maxHeight: '120px', overflowY: 'auto', background: '#ffffff', border: '1px solid #e2e8f0', padding: '0.5rem', borderRadius: '6px', marginTop: '0.4rem', fontSize: '0.85rem' }}>
                        {importResult.unmatched_names.map((name, idx) => (
                          <span key={idx} style={{ display: 'inline-block', background: '#fee2e2', color: '#991b1b', border: '1px solid #fca5a5', borderRadius: '4px', padding: '2px 8px', margin: '3px' }}>
                            {name}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {importResult.errors.length > 0 && (
                    <div style={{ marginTop: '1rem', paddingTop: '0.8rem', borderTop: '1px dashed #cbd5e1' }}>
                      <strong style={{ color: '#dc2626', fontSize: '0.9rem' }}>❌ エラー行 ({importResult.errors.length}件):</strong>
                      <ul style={{ margin: '0.3rem 0 0 0', paddingLeft: '1.2rem', fontSize: '0.85rem', color: '#dc2626' }}>
                        {importResult.errors.map((err, idx) => (
                          <li key={idx}>行 {err.line}: {err.message}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="att-modal__buttons" style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.5rem', paddingTop: '1rem', borderTop: '1px solid #e2e8f0' }}>
              <button
                type="button"
                className="att-btn att-btn--secondary"
                onClick={() => {
                  setShowImportModal(false);
                  setImportFile(null);
                  setImportResult(null);
                  setImportError(null);
                }}
              >
                閉じる
              </button>
              <button
                type="button"
                className="att-btn att-btn--primary"
                disabled={!importFile || importLoading}
                onClick={handleImportCsv}
              >
                {importLoading ? 'インポート中...' : 'インポート実行'}
              </button>
            </div>
          </div>
        </div>
      )}

      {showGuide && (
        <AttendanceGuideModal
          isAdmin={isAdmin}
          token={auth.token || ''}
          onClose={() => setShowGuide(false)}
        />
      )}

      {showWorkingReportModal && auth.token && (
        <WorkingHoursReportModal
          token={auth.token}
          yearMonth={yearMonth}
          userId={isAdmin ? (selectedUser?.user_id || undefined) : undefined}
          onClose={() => setShowWorkingReportModal(false)}
        />
      )}

      {showPaymentModal && (
        <PaymentInfoModal
          summaries={summaries}
          yearMonth={yearMonth}
          onClose={() => setShowPaymentModal(false)}
        />
      )}

      {/* datalist は不要になったため削除 */}
    </div>
  );
}
