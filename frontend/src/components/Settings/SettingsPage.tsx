import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';
import {
  applyImportSettings,
  exportSettings,
  getSettings,
  patchSettings,
  previewImportSettings,
  exportDatabaseBackup,
  restoreDatabaseBackup,
} from '../../api/settings';
import { syncShiftsNow } from '../../api/shifts';
import { getUsers } from '../../api/user';
import type { UserResponse } from '../../types/user';
import { ApiError } from '../../types/error';
import type { SettingsExportFile, SettingsImportResult, SystemSettings, AlertRule } from '../../types/settings';
import type { UseAuth } from '../../hooks/useAuth';
import { PunchDeviceManager } from './PunchDeviceManager';
import { SettingsGuideModal } from './SettingsGuideModal';
import { AttendanceAlertRulesManager } from './AttendanceAlertRulesManager';
import { ManualReportModal } from './ManualReportModal';
import './SettingsPage.css';

interface Props {
  auth: UseAuth;
  onSiteNameChange: (name: string) => void;
  onSiteSubtitleChange: (subtitle: string) => void;
}

function apiErrorMessage(err: ApiError): string {
  return err.body.message || '操作に失敗しました。もう一度お試しください。';
}

// ===== インポート確認ダイアログ =====

interface ImportDialogProps {
  file: SettingsExportFile;
  preview: SettingsImportResult;
  onClose: () => void;
  onApply: () => void;
  applying: boolean;
}

function ImportDialog({ file, preview, onClose, onApply, applying }: ImportDialogProps) {
  return (
    <div className="settings-modal-overlay" role="dialog" aria-modal="true">
      <div className="settings-modal">
        <h2 className="settings-modal__title">設定をインポート</h2>
        {preview.warnings.length > 0 && (
          <div className="settings-modal__warnings">
            {preview.warnings.map((w, i) => (
              <p key={i} className="settings-modal__warning-item">
                ⚠ {w}
              </p>
            ))}
          </div>
        )}
        <dl className="settings-modal__meta">
          {file.exported_at && (
            <>
              <dt>エクスポート日時</dt>
              <dd>{new Date(file.exported_at).toLocaleString('ja-JP')}</dd>
            </>
          )}
          {file.exported_by && (
            <>
              <dt>エクスポート者</dt>
              <dd>{file.exported_by}</dd>
            </>
          )}
        </dl>
        <h3 className="settings-modal__section-title">変更内容のプレビュー</h3>
        {preview.changes.length === 0 ? (
          <p className="settings-modal__no-change">変更はありません</p>
        ) : (
          <ul className="settings-modal__changes">
            {preview.changes.map((c) => (
              <li key={c.key}>
                <span className="settings-modal__change-key">{c.key}</span>:{' '}
                <span className="settings-modal__change-before">
                  {c.before === null ? '(未設定)' : String(c.before)}
                </span>{' '}
                →{' '}
                <span className="settings-modal__change-after">
                  {c.after === null ? '(未設定)' : String(c.after)}
                </span>
              </li>
            ))}
          </ul>
        )}
        {preview.ignored_keys.length > 0 && (
          <p className="settings-modal__ignored">
            変更なし・スキップ: {preview.ignored_keys.join(', ')}
          </p>
        )}
        <div className="settings-modal__actions">
          <button
            type="button"
            className="settings-modal__btn settings-modal__btn--secondary"
            onClick={onClose}
            disabled={applying}
          >
            キャンセル
          </button>
          <button
            type="button"
            className="settings-modal__btn settings-modal__btn--primary"
            onClick={onApply}
            disabled={applying || preview.changes.length === 0}
          >
            {applying ? '適用中...' : '適用する'}
          </button>
        </div>
      </div>
    </div>
  );
}

// ===== メインページ =====

const HOURS = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'));
const MINUTES = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, '0'));

export function SettingsPage({ auth, onSiteNameChange, onSiteSubtitleChange }: Props) {
  const { token } = auth;

  const [loadError, setLoadError] = useState<string | null>(null);
  const [current, setCurrent] = useState<SystemSettings | null>(null);
  const [showGuide, setShowGuide] = useState(false);

  // フォーム値
  const [cooldown, setCooldown] = useState('');
  const [earlyMinutes, setEarlyMinutes] = useState('');
  const [icalUrl, setIcalUrl] = useState('');
  const [syncTime, setSyncTime] = useState('');
  const [syncIntervalMinutes, setSyncIntervalMinutes] = useState('');
  const [siteName, setSiteName] = useState('');
  const [siteSubtitle, setSiteSubtitle] = useState('');
  const [punchResultDisplaySeconds, setPunchResultDisplaySeconds] = useState('');
  const [monthlyReportTime, setMonthlyReportTime] = useState('');
  const [monthlyReportSubject, setMonthlyReportSubject] = useState('');
  const [monthlyReportBody, setMonthlyReportBody] = useState('');
  const [enabledMonthlyReport, setEnabledMonthlyReport] = useState(false);
  const [loginTokenExpireHours, setLoginTokenExpireHours] = useState('');
  const [enableGoogleSignup, setEnableGoogleSignup] = useState(false);
  const [overtimeAllowanceMinutes, setOvertimeAllowanceMinutes] = useState('');
  const [attendanceAlertRules, setAttendanceAlertRules] = useState<AlertRule[]>([]);
  const [workingReportDefaultContent, setWorkingReportDefaultContent] = useState('青学つくまなラボ 利用者対応');
  const [workingReportDefaultHourlyWage, setWorkingReportDefaultHourlyWage] = useState('1280');
  const [facePunchEnabled, setFacePunchEnabled] = useState(false);
  const [faceMatchThreshold, setFaceMatchThreshold] = useState('0.40');
  const [faceMatchThresholdNoShift, setFaceMatchThresholdNoShift] = useState('0.38');
  const [facePunchCountdownSeconds, setFacePunchCountdownSeconds] = useState('3');

  const [syncHour, syncMinute] = syncTime && syncTime.includes(':') ? syncTime.split(':') : ['', ''];
  const [monthlyReportHour, monthlyReportMinute] = monthlyReportTime && monthlyReportTime.includes(':') ? monthlyReportTime.split(':') : ['', ''];

  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [saving, setSaving] = useState(false);

  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const [importFile, setImportFile] = useState<SettingsExportFile | null>(null);
  const [importPreview, setImportPreview] = useState<SettingsImportResult | null>(null);
  const [importParseError, setImportParseError] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // データベースのフルバックアップ用 state
  const [dbExporting, setDbExporting] = useState(false);
  const [dbRestoring, setDbRestoring] = useState(false);
  const [dbError, setDbError] = useState<string | null>(null);
  const [dbSuccess, setDbSuccess] = useState<string | null>(null);
  const dbFileInputRef = useRef<HTMLInputElement>(null);

  // シフト同期用 state
  const [syncing, setSyncing] = useState(false);
  const [syncResult, setSyncResult] = useState<{
    success: boolean;
    message: string;
    stats?: {
      inserted: number;
      updated: number;
      deleted: number;
      skipped: number;
    };
  } | null>(null);

  async function handleSyncNow() {
    if (!token) return;
    setSyncing(true);
    setSyncResult(null);
    try {
      const res = await syncShiftsNow(token);
      setSyncResult({
        success: true,
        message: res.message || '同期が正常に完了しました',
        stats: res.stats,
      });
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? apiErrorMessage(err) : '同期に失敗しました';
      setSyncResult({
        success: false,
        message: msg,
      });
    } finally {
      setSyncing(false);
    }
  }

  // 月次レポート手動送信用 state
  const [showManualReportModal, setShowManualReportModal] = useState(false);
  const [employeeUsers, setEmployeeUsers] = useState<UserResponse[]>([]);

  useEffect(() => {
    if (!token) return;
    getUsers(token)
      .then((res) => {
        const activeEmps = res.users.filter(
          (u: UserResponse) => u.role === 'employee' && u.is_active
        );
        setEmployeeUsers(activeEmps);
      })
      .catch((err) => {
        console.error('従業員一覧の取得に失敗しました:', err);
      });
  }, [token]);



  async function handleDbExport() {
    if (!token) return;
    setDbError(null);
    setDbSuccess(null);
    setDbExporting(true);
    try {
      await exportDatabaseBackup(token);
      setDbSuccess('データベースのバックアップをダウンロードしました');
      setTimeout(() => setDbSuccess(null), 3000);
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? apiErrorMessage(err) : 'バックアップに失敗しました';
      setDbError(msg);
    } finally {
      setDbExporting(false);
    }
  }

  async function handleDbRestoreFileChange(e: ChangeEvent<HTMLInputElement>) {
    setDbError(null);
    setDbSuccess(null);
    const file = e.target.files?.[0];
    if (!file) return;
    if (e.target) e.target.value = '';

    const confirmRestore = window.confirm(
      '警告：データベースを復元すると、既存のすべてのデータ（ユーザー、勤怠、カード等）が完全に上書きされ、元に戻せません。本当に復元を実行しますか？'
    );
    if (!confirmRestore) return;

    if (!token) return;
    setDbRestoring(true);
    try {
      await restoreDatabaseBackup(token, file);
      setDbSuccess('データベースを正常に復元しました。');
      // 設定値をリロード
      const s = await getSettings(token);
      setCurrent(s);
      setCooldown(String(s.punch_cooldown_seconds));
      setEarlyMinutes(String(s.shift_checkin_early_minutes));
      setIcalUrl(s.shift_ical_url ?? '');
      setSyncTime(s.shift_sync_time ?? '');
      setSyncIntervalMinutes(String(s.shift_sync_interval_minutes));
      setSiteName(s.site_name ?? 'Kint');
      onSiteNameChange(s.site_name ?? 'Kint');
      setSiteSubtitle(s.site_subtitle ?? 'NFC 勤怠管理システム');
      onSiteSubtitleChange(s.site_subtitle ?? 'NFC 勤怠管理システム');
      setPunchResultDisplaySeconds(String(s.punch_result_display_seconds));
      setMonthlyReportTime(s.monthly_report_time ?? '');
      setMonthlyReportSubject(s.monthly_report_subject ?? '');
      setMonthlyReportBody(s.monthly_report_body ?? '');
      setEnabledMonthlyReport(!!s.monthly_report_time);
      setLoginTokenExpireHours(String(s.login_token_expire_hours));
      setEnableGoogleSignup(s.enable_google_signup);
      setOvertimeAllowanceMinutes(String(s.overtime_allowance_minutes ?? 30));
      setAttendanceAlertRules(s.attendance_alert_rules || []);
      setWorkingReportDefaultContent(s.working_report_default_content ?? '青学つくまなラボ 利用者対応');
      setWorkingReportDefaultHourlyWage(String(s.working_report_default_hourly_wage ?? 1280));
      setFacePunchEnabled(s.face_punch_enabled ?? false);
      setFaceMatchThreshold(String(s.face_match_threshold ?? 0.4));
      setFaceMatchThresholdNoShift(String(s.face_match_threshold_no_shift ?? 0.38));
      setFacePunchCountdownSeconds(String(s.face_punch_countdown_seconds ?? 3));
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? apiErrorMessage(err) : '復元に失敗しました';
      setDbError(msg);
    } finally {
      setDbRestoring(false);
    }
  }

  useEffect(() => {
    if (!token) return;
    getSettings(token)
      .then((s) => {
        setCurrent(s);
        setCooldown(String(s.punch_cooldown_seconds));
        setEarlyMinutes(String(s.shift_checkin_early_minutes));
        setIcalUrl(s.shift_ical_url ?? '');
        setSyncTime(s.shift_sync_time ?? '');
        setSyncIntervalMinutes(String(s.shift_sync_interval_minutes));
        setSiteName(s.site_name ?? 'Kint');
        setSiteSubtitle(s.site_subtitle ?? 'NFC 勤怠管理システム');
        setPunchResultDisplaySeconds(String(s.punch_result_display_seconds));
        setMonthlyReportTime(s.monthly_report_time ?? '');
        setMonthlyReportSubject(s.monthly_report_subject ?? '');
        setMonthlyReportBody(s.monthly_report_body ?? '');
        setEnabledMonthlyReport(!!s.monthly_report_time);
        setLoginTokenExpireHours(String(s.login_token_expire_hours));
        setEnableGoogleSignup(s.enable_google_signup);
        setOvertimeAllowanceMinutes(String(s.overtime_allowance_minutes ?? 30));
        setAttendanceAlertRules(s.attendance_alert_rules || []);
        setWorkingReportDefaultContent(s.working_report_default_content ?? '青学つくまなラボ 利用者対応');
        setWorkingReportDefaultHourlyWage(String(s.working_report_default_hourly_wage ?? 1280));
        setFacePunchEnabled(s.face_punch_enabled ?? false);
        setFaceMatchThreshold(String(s.face_match_threshold ?? 0.4));
        setFaceMatchThresholdNoShift(String(s.face_match_threshold_no_shift ?? 0.38));
        setFacePunchCountdownSeconds(String(s.face_punch_countdown_seconds ?? 3));
      })
      .catch((err: unknown) => {
        const msg =
          err instanceof ApiError ? apiErrorMessage(err) : '設定の読み込みに失敗しました';
        setLoadError(msg);
      });
  }, [token]);

  // ----- バリデーション -----

  function validateForm(): string | null {
    if (siteName.trim() === '') {
      return 'サイト名を入力してください';
    }
    if (siteSubtitle.trim() === '') {
      return 'サイトのサブタイトルを入力してください';
    }
    const c = Number(cooldown);
    if (!Number.isInteger(c) || c < 0 || c > 3600) {
      return '連続打刻クールダウンは 0〜3600 の整数で入力してください';
    }
    const e = Number(earlyMinutes);
    if (!Number.isInteger(e) || e < 0 || e > 120) {
      return 'シフト開始前チェックイン許容時間は 0〜120 の整数で入力してください';
    }
    const p = Number(punchResultDisplaySeconds);
    if (!Number.isInteger(p) || p < 1 || p > 300) {
      return '打刻メッセージ表示時間は 1〜300 の整数で入力してください';
    }
    if (icalUrl !== '' && !/^https?:\/\//.test(icalUrl)) {
      return 'iCal URL は http:// または https:// で始まる URL を入力してください';
    }
    if (syncTime !== '' && !/^([01]\d|2[0-3]):[0-5]\d$/.test(syncTime)) {
      return '自動同期時刻は HH:MM 形式（例: 03:00）で入力してください';
    }
    const si = Number(syncIntervalMinutes);
    if (!Number.isInteger(si) || si < 0 || si > 1440) {
      return '日中の同期間隔は 0〜1440 の整数で入力してください';
    }
    if (enabledMonthlyReport) {
      if (monthlyReportTime.trim() === '') {
        return '自動通知時刻を入力してください';
      }
      if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(monthlyReportTime)) {
        return '自動通知時刻は HH:MM 形式（例: 20:00）で入力してください';
      }
    }
    const l = Number(loginTokenExpireHours);
    if (!Number.isInteger(l) || l < 1 || l > 8760) {
      return 'ログイン継続時間は 1〜8760 の整数で入力してください';
    }
    const oa = Number(overtimeAllowanceMinutes);
    if (!Number.isInteger(oa) || oa < 0 || oa > 120) {
      return 'シフト超過許容時間は 0〜120 の整数で入力してください';
    }
    const hw = Number(workingReportDefaultHourlyWage);
    if (workingReportDefaultHourlyWage.trim() === '' || !Number.isInteger(hw) || hw < 0 || hw > 100000) {
      return 'デフォルト単価（時給）は 0〜100000 の整数で入力してください';
    }
    if (facePunchEnabled) {
      const t1 = Number(faceMatchThreshold);
      if (Number.isNaN(t1) || t1 < 0.2 || t1 > 0.8) {
        return '顔認証の一致判定しきい値は 0.2〜0.8 で入力してください';
      }
      const t2 = Number(faceMatchThresholdNoShift);
      if (Number.isNaN(t2) || t2 < 0.2 || t2 > 0.8) {
        return '顔認証の一致判定しきい値（シフト外）は 0.2〜0.8 で入力してください';
      }
      const cd = Number(facePunchCountdownSeconds);
      if (!Number.isInteger(cd) || cd < 0 || cd > 30) {
        return '顔認証打刻のカウントダウン秒数は 0〜30 の整数で入力してください';
      }
    }
    return null;
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    setSaveError(null);
    setSaveSuccess(false);
    const validationError = validateForm();
    if (validationError) {
      setSaveError(validationError);
      return;
    }
    if (!token) return;
    setSaving(true);
    try {
      const updated = await patchSettings(token, {
        punch_cooldown_seconds: Number(cooldown),
        shift_checkin_early_minutes: Number(earlyMinutes),
        shift_ical_url: icalUrl || null,
        shift_sync_time: syncTime || null,
        shift_sync_interval_minutes: Number(syncIntervalMinutes),
        site_name: siteName.trim(),
        site_subtitle: siteSubtitle.trim(),
        punch_result_display_seconds: Number(punchResultDisplaySeconds),
        monthly_report_time: enabledMonthlyReport ? (monthlyReportTime || null) : null,
        monthly_report_subject: monthlyReportSubject.trim(),
        monthly_report_body: monthlyReportBody,
        login_token_expire_hours: Number(loginTokenExpireHours),
        enable_google_signup: enableGoogleSignup,
        overtime_allowance_minutes: Number(overtimeAllowanceMinutes),
        attendance_alert_rules: attendanceAlertRules,
        working_report_default_content: workingReportDefaultContent.trim() || '青学つくまなラボ 利用者対応',
        working_report_default_hourly_wage: Number(workingReportDefaultHourlyWage),
        face_punch_enabled: facePunchEnabled,
        face_match_threshold: Number(faceMatchThreshold),
        face_match_threshold_no_shift: Number(faceMatchThresholdNoShift),
        face_punch_countdown_seconds: Number(facePunchCountdownSeconds),
      });
      setCurrent(updated);
      onSiteNameChange(updated.site_name);
      onSiteSubtitleChange(updated.site_subtitle);
        setSaveSuccess(true);
        setTimeout(() => setSaveSuccess(false), 3000);
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? apiErrorMessage(err) : '保存に失敗しました';
      setSaveError(msg);
    } finally {
      setSaving(false);
    }
  }

  async function handleExport() {
    if (!token) return;
    setExportError(null);
    setExporting(true);
    try {
      await exportSettings(token);
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? apiErrorMessage(err) : 'エクスポートに失敗しました';
      setExportError(msg);
    } finally {
      setExporting(false);
    }
  }

  async function handleFileChange(e: ChangeEvent<HTMLInputElement>) {
    setImportParseError(null);
    const file = e.target.files?.[0];
    if (!file) return;
    if (e.target) e.target.value = '';

    let parsed: SettingsExportFile;
    try {
      const text = await file.text();
      parsed = JSON.parse(text) as SettingsExportFile;
      if (!parsed.settings || typeof parsed.settings !== 'object') {
        throw new Error('settings フィールドが見つかりません');
      }
    } catch {
      setImportParseError('ファイルの形式が正しくありません（JSON を確認してください）');
      return;
    }

    if (!token) return;
    try {
      const preview = await previewImportSettings(token, parsed);
      setImportFile(parsed);
      setImportPreview(preview);
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError ? apiErrorMessage(err) : 'プレビューの取得に失敗しました';
      setImportParseError(msg);
    }
  }

  async function handleApply() {
    if (!token || !importFile) return;
    setApplying(true);
    try {
      const result = await applyImportSettings(token, importFile);
      if (result.applied) {
        setCurrent(result.applied);
        setCooldown(String(result.applied.punch_cooldown_seconds));
        setEarlyMinutes(String(result.applied.shift_checkin_early_minutes));
        setIcalUrl(result.applied.shift_ical_url ?? '');
        setSyncTime(result.applied.shift_sync_time ?? '');
        setSyncIntervalMinutes(String(result.applied.shift_sync_interval_minutes));
        setSiteName(result.applied.site_name ?? 'Kint');
        onSiteNameChange(result.applied.site_name ?? 'Kint');
        setSiteSubtitle(result.applied.site_subtitle ?? 'NFC 勤怠管理システム');
        onSiteSubtitleChange(result.applied.site_subtitle ?? 'NFC 勤怠管理システム');
        setPunchResultDisplaySeconds(String(result.applied.punch_result_display_seconds));
        setMonthlyReportTime(result.applied.monthly_report_time ?? '');
        setMonthlyReportSubject(result.applied.monthly_report_subject ?? '');
        setMonthlyReportBody(result.applied.monthly_report_body ?? '');
        setEnabledMonthlyReport(!!result.applied.monthly_report_time);
        setLoginTokenExpireHours(String(result.applied.login_token_expire_hours));
        setEnableGoogleSignup(result.applied.enable_google_signup);
        setOvertimeAllowanceMinutes(String(result.applied.overtime_allowance_minutes ?? 30));
        setAttendanceAlertRules(result.applied.attendance_alert_rules || []);
        setFacePunchEnabled(result.applied.face_punch_enabled ?? false);
        setFaceMatchThreshold(String(result.applied.face_match_threshold ?? 0.4));
        setFaceMatchThresholdNoShift(String(result.applied.face_match_threshold_no_shift ?? 0.38));
        setFacePunchCountdownSeconds(String(result.applied.face_punch_countdown_seconds ?? 3));
      }
      setImportFile(null);
      setImportPreview(null);
      setSaveSuccess(true);
      setTimeout(() => setSaveSuccess(false), 3000);
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError ? apiErrorMessage(err) : 'インポートの適用に失敗しました';
      setSaveError(msg);
      setImportFile(null);
      setImportPreview(null);
    } finally {
      setApplying(false);
    }
  }

  // ----- render -----

  if (loadError) {
    return (
      <div className="settings-page">
        <p className="settings-error">{loadError}</p>
      </div>
    );
  }

  if (!current) {
    return (
      <div className="settings-page">
        <p className="settings-loading">読み込み中...</p>
      </div>
    );
  }

  return (
    <div className="settings-page">
      <div className="settings-page__header">
        <h1 className="settings-page__title">システム設定</h1>
        <button
          type="button"
          className="settings-btn settings-btn--secondary settings-btn--guide"
          onClick={() => setShowGuide(true)}
          style={{ display: 'inline-flex', alignItems: 'center', gap: '0.25rem' }}
        >
          <span>📖</span> 使い方ガイド
        </button>
      </div>

      <form onSubmit={handleSave} noValidate>
        <section className="settings-section">
          <h2 className="settings-section__title">一般設定</h2>
          <div className="settings-field">
            <label htmlFor="siteName" className="settings-field__label">
              サイト名
            </label>
            <input
              id="siteName"
              type="text"
              className="settings-field__input settings-field__input--wide"
              placeholder="Kint"
              value={siteName}
              onChange={(e) => setSiteName(e.target.value)}
            />
            <p className="settings-field__hint">ヘッダーやログイン画面、ブラウザタブのタイトルに使用されます</p>
          </div>
          <div className="settings-field">
            <label htmlFor="siteSubtitle" className="settings-field__label">
              サイトのサブタイトル
            </label>
            <input
              id="siteSubtitle"
              type="text"
              className="settings-field__input settings-field__input--wide"
              placeholder="NFC 勤怠管理システム"
              value={siteSubtitle}
              onChange={(e) => setSiteSubtitle(e.target.value)}
            />
            <p className="settings-field__hint">トップページなどで使用されるサブタイトルです</p>
          </div>
          <div className="settings-field">
            <label htmlFor="loginTokenExpireHours" className="settings-field__label">
              ログイン継続時間
            </label>
            <div className="settings-field__input-row">
              <input
                id="loginTokenExpireHours"
                type="number"
                className="settings-field__input"
                min={1}
                max={8760}
                value={loginTokenExpireHours}
                onChange={(e) => setLoginTokenExpireHours(e.target.value)}
              />
              <span className="settings-field__unit">時間（1〜8760）</span>
            </div>
            <p className="settings-field__hint">ログイン後のセッションの有効期限を設定します。デフォルトは168時間（7日間）です。</p>
          </div>
          <div className="settings-field">
            <div className="settings-field__switch-row">
              <label htmlFor="enableGoogleSignup" className="settings-field__label">
                Googleログインからの新規ユーザー登録を許可する
              </label>
              <label className="settings-switch">
                <input
                  id="enableGoogleSignup"
                  type="checkbox"
                  checked={enableGoogleSignup}
                  onChange={(e) => setEnableGoogleSignup(e.target.checked)}
                />
                <span className="settings-switch__slider"></span>
              </label>
            </div>
            <p className="settings-field__hint">無効にすると、登録済みのユーザーのみGoogleログインが可能になり、未登録のGoogleアカウントからの新規登録は拒否されます。</p>
          </div>
        </section>

        <section className="settings-section">
          <h2 className="settings-section__title">打刻規則</h2>

          <div className="settings-field">
            <label htmlFor="earlyMinutes" className="settings-field__label">
              シフト開始前打刻の許容時間
            </label>
            <div className="settings-field__input-row">
              <input
                id="earlyMinutes"
                type="number"
                className="settings-field__input"
                min={0}
                max={120}
                value={earlyMinutes}
                onChange={(e) => setEarlyMinutes(e.target.value)}
              />
              <span className="settings-field__unit">分（0〜120）</span>
            </div>
            <p className="settings-field__hint">シフト開始時刻より前に出勤打刻した際、シフト開始時刻に丸めるための許容時間です</p>
          </div>

          <div className="settings-field">
            <label htmlFor="overtimeAllowanceMinutes" className="settings-field__label">
              シフト超過許容時間
            </label>
            <div className="settings-field__input-row">
              <input
                id="overtimeAllowanceMinutes"
                type="number"
                className="settings-field__input"
                min={0}
                max={120}
                value={overtimeAllowanceMinutes}
                onChange={(e) => setOvertimeAllowanceMinutes(e.target.value)}
              />
              <span className="settings-field__unit">分（0〜120）</span>
            </div>
            <p className="settings-field__hint">シフト終了時刻より後に退勤打刻した際、シフト終了時刻に丸めるための許容時間です</p>
          </div>

          <div className="settings-field">
            <label htmlFor="cooldown" className="settings-field__label">
              連続打刻クールダウン
            </label>
            <div className="settings-field__input-row">
              <input
                id="cooldown"
                type="number"
                className="settings-field__input"
                min={0}
                max={3600}
                value={cooldown}
                onChange={(e) => setCooldown(e.target.value)}
              />
              <span className="settings-field__unit">秒（0〜3600）</span>
            </div>
          </div>

          <div className="settings-field">
            <label htmlFor="punchResultDisplaySeconds" className="settings-field__label">
              打刻結果表示時間
            </label>
            <div className="settings-field__input-row">
              <input
                id="punchResultDisplaySeconds"
                type="number"
                className="settings-field__input"
                min={1}
                max={300}
                value={punchResultDisplaySeconds}
                onChange={(e) => setPunchResultDisplaySeconds(e.target.value)}
              />
              <span className="settings-field__unit">秒（1〜300）</span>
            </div>
            <p className="settings-field__hint">打刻完了メッセージおよびエラーメッセージを画面に表示しておく秒数です</p>
          </div>
        </section>

        <section className="settings-section">
          <h2 className="settings-section__title">勤務時間報告書</h2>
          <div className="settings-field">
            <label htmlFor="workingReportDefaultContent" className="settings-field__label">
              デフォルト勤務内容
            </label>
            <input
              id="workingReportDefaultContent"
              type="text"
              className="settings-field__input settings-field__input--wide"
              placeholder="青学つくまなラボ 利用者対応"
              value={workingReportDefaultContent}
              onChange={(e) => setWorkingReportDefaultContent(e.target.value)}
            />
            <p className="settings-field__hint">勤務時間報告書の全勤務行に適用されるデフォルトの勤務内容です</p>
          </div>

          <div className="settings-field">
            <label htmlFor="workingReportDefaultHourlyWage" className="settings-field__label">
              デフォルト単価（時給）
            </label>
            <div className="settings-field__input-row">
              <input
                id="workingReportDefaultHourlyWage"
                type="number"
                className="settings-field__input"
                min={0}
                max={100000}
                value={workingReportDefaultHourlyWage}
                onChange={(e) => setWorkingReportDefaultHourlyWage(e.target.value)}
              />
              <span className="settings-field__unit">円 / 時間</span>
            </div>
            <p className="settings-field__hint">
              ユーザー個別の時給単価が未設定の場合に使用します（初期値: 1280円＝令和8年10月発効 東京都最低賃金）
            </p>
          </div>
        </section>

        <section className="settings-section">
          <h2 className="settings-section__title">シフトカレンダー</h2>

          <div className="settings-field">
            <label htmlFor="icalUrl" className="settings-field__label">
              iCal 同期 URL
            </label>
            <input
              id="icalUrl"
              type="url"
              className="settings-field__input settings-field__input--wide"
              placeholder="https://example.com/calendar.ics"
              value={icalUrl}
              onChange={(e) => setIcalUrl(e.target.value)}
            />
            <p className="settings-field__hint">未入力で「未設定」扱い</p>
          </div>

          <div className="settings-field">
            <label htmlFor="syncHour" className="settings-field__label">
              自動同期時刻
            </label>
            <div className="settings-field__input-row">
              <select
                id="syncHour"
                className="settings-field__select"
                value={syncHour}
                onChange={(e) => {
                  const h = e.target.value;
                  if (h === '') {
                    setSyncTime('');
                  } else {
                    const m = syncMinute || '00';
                    setSyncTime(`${h}:${m}`);
                  }
                }}
              >
                <option value="">--</option>
                {HOURS.map((h) => (
                  <option key={h} value={h}>{h}</option>
                ))}
              </select>
              <span className="settings-field__unit">時</span>
              <select
                id="syncMinute"
                className="settings-field__select"
                value={syncMinute}
                onChange={(e) => {
                  const m = e.target.value;
                  if (m === '') {
                    setSyncTime('');
                  } else {
                    const h = syncHour || '00';
                    setSyncTime(`${h}:${m}`);
                  }
                }}
              >
                <option value="">--</option>
                {MINUTES.map((m) => (
                  <option key={m} value={m}>{m}</option>
                ))}
              </select>
              <span className="settings-field__unit">分（両方選択で有効、未選択で自動同期 OFF）</span>
            </div>
            <p className="settings-field__hint">毎日この時刻に iCal からシフトを自動取り込みします</p>
          </div>

          <div className="settings-field">
            <label htmlFor="syncIntervalMinutes" className="settings-field__label">
              日中の同期間隔
            </label>
            <div className="settings-field__input-row">
              <input
                id="syncIntervalMinutes"
                type="number"
                className="settings-field__input"
                min={0}
                max={1440}
                value={syncIntervalMinutes}
                onChange={(e) => setSyncIntervalMinutes(e.target.value)}
              />
              <span className="settings-field__unit">分ごと（0〜1440、0 で無効）</span>
            </div>
            <p className="settings-field__hint">
              当日のシフト変更を反映するため、この間隔で iCal を取り込みます。打刻時に「シフトなし」「シフト開始前」「超過」と判定されそうな場合も、その場で最新のシフトを取り直して判定します
            </p>
          </div>

          <div className="settings-field" style={{ marginTop: '1.25rem' }}>
            <button
              type="button"
              className="settings-btn settings-btn--secondary"
              onClick={handleSyncNow}
              disabled={syncing}
            >
              {syncing ? '同期中...' : '直ちに同期する'}
            </button>
            {syncResult && (
              <div
                className={`settings-sync-result ${
                  syncResult.success ? 'settings-sync-result--success' : 'settings-sync-result--error'
                }`}
              >
                {syncResult.success ? (
                  <p style={{ margin: 0 }}>
                    {syncResult.message}
                    {syncResult.stats &&
                      ` (追加: ${syncResult.stats.inserted}件, 更新: ${syncResult.stats.updated}件, 削除: ${syncResult.stats.deleted}件, スキップ: ${syncResult.stats.skipped}件)`}
                  </p>
                ) : (
                  <p style={{ margin: 0 }}>同期エラー: {syncResult.message}</p>
                )}
              </div>
            )}
          </div>
        </section>

        <section className="settings-section">
          <h2 className="settings-section__title">月次勤怠レポート通知</h2>

          <div className="settings-field">
            <div className="settings-field__switch-row">
              <label htmlFor="enableMonthlyReport" className="settings-field__label">
                月末の自動メール通知を有効にする
              </label>
              <label className="settings-switch">
                <input
                  id="enableMonthlyReport"
                  type="checkbox"
                  checked={enabledMonthlyReport}
                  onChange={(e) => {
                    setEnabledMonthlyReport(e.target.checked);
                    if (e.target.checked && !monthlyReportTime) {
                      setMonthlyReportTime('20:00');
                    }
                  }}
                />
                <span className="settings-switch__slider"></span>
              </label>
            </div>
          </div>

          <div className={`settings-field ${!enabledMonthlyReport ? 'settings-field--disabled' : ''}`}>
            <label htmlFor="monthlyReportHour" className="settings-field__label">
              自動通知時刻
            </label>
            <div className="settings-field__input-row">
              <select
                id="monthlyReportHour"
                className="settings-field__select"
                value={monthlyReportHour}
                onChange={(e) => {
                  const h = e.target.value;
                  if (h === '') {
                    setMonthlyReportTime('');
                  } else {
                    const m = monthlyReportMinute || '00';
                    setMonthlyReportTime(`${h}:${m}`);
                  }
                }}
                disabled={!enabledMonthlyReport}
              >
                <option value="">--</option>
                {HOURS.map((h) => (
                  <option key={h} value={h}>{h}</option>
                ))}
              </select>
              <span className="settings-field__unit">時</span>
              <select
                id="monthlyReportMinute"
                className="settings-field__select"
                value={monthlyReportMinute}
                onChange={(e) => {
                  const m = e.target.value;
                  if (m === '') {
                    setMonthlyReportTime('');
                  } else {
                    const h = monthlyReportHour || '00';
                    setMonthlyReportTime(`${h}:${m}`);
                  }
                }}
                disabled={!enabledMonthlyReport}
              >
                <option value="">--</option>
                {MINUTES.map((m) => (
                  <option key={m} value={m}>{m}</option>
                ))}
              </select>
              <span className="settings-field__unit">分</span>
            </div>
            <p className="settings-field__hint">毎月末日のこの時刻に、当月の勤務実績レポートを従業員（管理者を除く）にメール通知します</p>
          </div>

          <div className="settings-field">
            <label htmlFor="monthlyReportSubject" className="settings-field__label">
              レポートメール件名
            </label>
            <input
              id="monthlyReportSubject"
              type="text"
              className="settings-field__input settings-field__input--wide"
              value={monthlyReportSubject}
              onChange={(e) => setMonthlyReportSubject(e.target.value)}
              placeholder="【{site_name}】{year}年{month}月 勤務実績レポート"
            />
            <p className="settings-field__hint">送信される月次レポートメールの件名テンプレートです。</p>
          </div>

          <div className="settings-field">
            <label htmlFor="monthlyReportBody" className="settings-field__label">
              レポートメール本文
            </label>
            <textarea
              id="monthlyReportBody"
              rows={10}
              className="settings-field__input settings-field__input--wide"
              style={{ fontFamily: 'monospace', fontSize: '0.9rem', lineHeight: '1.5' }}
              value={monthlyReportBody}
              onChange={(e) => setMonthlyReportBody(e.target.value)}
            />
            <div className="settings-field__hint" style={{ marginTop: '0.5rem' }}>
              <p style={{ margin: '0 0 0.25rem 0', fontWeight: 'bold' }}>利用可能な変数（埋め込みプレースホルダー）:</p>
              <ul style={{ margin: 0, paddingLeft: '1.2rem', display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: '0.25rem' }}>
                <li><code>{'{user_name}'}</code>: 従業員名</li>
                <li><code>{'{site_name}'}</code>: サイト名</li>
                <li><code>{'{year}'}</code>: 対象年</li>
                <li><code>{'{month}'}</code>: 対象月</li>
                <li><code>{'{last_day}'}</code>: 月末日</li>
                <li><code>{'{working_days}'}</code>: 勤務日数</li>
                <li><code>{'{total_requested_hours}'}</code>: 申請勤務時間</li>
                <li><code>{'{total_working_hours}'}</code>: 総勤務時間</li>
                <li><code>{'{yearly_hours}'}</code>: 4月からの総勤務時間</li>
                <li><code>{'{app_base_url}'}</code>: サイトURL</li>
              </ul>
            </div>
          </div>

          <div className="settings-field" style={{ marginTop: '1.5rem', paddingTop: '1.25rem', borderTop: '1px solid var(--color-border-subtle, #e5e7eb)' }}>
            <button
              type="button"
              className="settings-btn settings-btn--secondary"
              onClick={() => setShowManualReportModal(true)}
            >
              手動で今すぐメール送信...
            </button>
            <p className="settings-field__hint" style={{ marginTop: '0.5rem' }}>
              対象年月および送信対象の従業員を指定して月次勤怠レポートメールを一括送信するダイアログを開きます
            </p>
          </div>
        </section>

        {showManualReportModal && token && (
          <ManualReportModal
            token={token}
            employeeUsers={employeeUsers}
            onClose={() => setShowManualReportModal(false)}
          />
        )}

        <section className="settings-section">
          <h2 className="settings-section__title">顔認証打刻</h2>

          <div className="settings-field">
            <div className="settings-field__switch-row">
              <label htmlFor="facePunchEnabled" className="settings-field__label">
                顔認証打刻を有効にする
              </label>
              <label className="settings-switch">
                <input
                  id="facePunchEnabled"
                  type="checkbox"
                  checked={facePunchEnabled}
                  onChange={(e) => setFacePunchEnabled(e.target.checked)}
                />
                <span className="settings-switch__slider"></span>
              </label>
            </div>
            <p className="settings-field__hint">
              有効にすると、打刻ページに「顔認証」タブが表示され、カメラで撮影した顔を照合して自動打刻します。
            </p>
          </div>

          <div className={`settings-field ${!facePunchEnabled ? 'settings-field--disabled' : ''}`}>
            <label htmlFor="faceMatchThreshold" className="settings-field__label">
              一致判定しきい値（シフトあり）
            </label>
            <div className="settings-field__input-row">
              <input
                id="faceMatchThreshold"
                type="number"
                className="settings-field__input"
                min={0.2}
                max={0.8}
                step={0.01}
                value={faceMatchThreshold}
                onChange={(e) => setFaceMatchThreshold(e.target.value)}
                disabled={!facePunchEnabled}
              />
              <span className="settings-field__unit">（0.2〜0.8、小さいほど厳しい）</span>
            </div>
            <p className="settings-field__hint">当日シフトがあるユーザーとの照合に使う距離のしきい値です。</p>
          </div>

          <div className={`settings-field ${!facePunchEnabled ? 'settings-field--disabled' : ''}`}>
            <label htmlFor="faceMatchThresholdNoShift" className="settings-field__label">
              一致判定しきい値（シフト外）
            </label>
            <div className="settings-field__input-row">
              <input
                id="faceMatchThresholdNoShift"
                type="number"
                className="settings-field__input"
                min={0.2}
                max={0.8}
                step={0.01}
                value={faceMatchThresholdNoShift}
                onChange={(e) => setFaceMatchThresholdNoShift(e.target.value)}
                disabled={!facePunchEnabled}
              />
              <span className="settings-field__unit">（0.2〜0.8、小さいほど厳しい）</span>
            </div>
            <p className="settings-field__hint">
              当日シフトのないユーザーはより高い一致度が必要で、打刻前にボタンでの確認を求めます。
            </p>
          </div>

          <div className={`settings-field ${!facePunchEnabled ? 'settings-field--disabled' : ''}`}>
            <label htmlFor="facePunchCountdownSeconds" className="settings-field__label">
              自動打刻までのカウントダウン秒数
            </label>
            <div className="settings-field__input-row">
              <input
                id="facePunchCountdownSeconds"
                type="number"
                className="settings-field__input"
                min={0}
                max={30}
                value={facePunchCountdownSeconds}
                onChange={(e) => setFacePunchCountdownSeconds(e.target.value)}
                disabled={!facePunchEnabled}
              />
              <span className="settings-field__unit">秒（0〜30）</span>
            </div>
            <p className="settings-field__hint">顔認識後、自動で打刻されるまでの猶予時間です。この間は「取消」で打刻を止められます。</p>
          </div>
        </section>

        <AttendanceAlertRulesManager
          rules={attendanceAlertRules}
          onChange={setAttendanceAlertRules}
        />

        {saveError && <p className="settings-error">{saveError}</p>}
        {saveSuccess && <p className="settings-success">設定を保存しました</p>}

        <div className="settings-actions">
          <button
            type="submit"
            className="settings-btn settings-btn--primary"
            disabled={saving}
          >
            {saving ? '保存中...' : '保存'}
          </button>
        </div>
      </form>

      <section className="settings-section">
        <h2 className="settings-section__title">設定のインポート／エクスポート</h2>
        {exportError && <p className="settings-error">{exportError}</p>}
        {importParseError && <p className="settings-error">{importParseError}</p>}
        <div className="settings-backup-actions">
          <button
            type="button"
            className="settings-btn settings-btn--secondary"
            onClick={handleExport}
            disabled={exporting}
          >
            {exporting ? 'エクスポート中...' : '↑ 設定をエクスポート'}
          </button>
          <button
            type="button"
            className="settings-btn settings-btn--secondary"
            onClick={() => fileInputRef.current?.click()}
          >
            ↓ 設定をインポート...
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept="application/json,.json"
            style={{ display: 'none' }}
            onChange={handleFileChange}
          />
        </div>
      </section>

      <section className="settings-section">
        <h2 className="settings-section__title">データベースのフルバックアップ</h2>
        <p className="settings-field__hint" style={{ marginBottom: '1rem' }}>
          勤怠記録、ユーザー情報、NFCカード登録を含むデータベース全体（SQLiteファイル）をバックアップ・復元します。
        </p>
        {dbError && <p className="settings-error">{dbError}</p>}
        {dbSuccess && <p className="settings-success">{dbSuccess}</p>}
        <div className="settings-backup-actions">
          <button
            type="button"
            className="settings-btn settings-btn--secondary"
            onClick={handleDbExport}
            disabled={dbExporting || dbRestoring}
          >
            {dbExporting ? 'ダウンロード中...' : '↑ データベースをダウンロード'}
          </button>
          <button
            type="button"
            className="settings-btn settings-btn--secondary"
            onClick={() => dbFileInputRef.current?.click()}
            disabled={dbExporting || dbRestoring}
          >
            {dbRestoring ? '復元中...' : '↓ データベースを復元...'}
          </button>
          <input
            ref={dbFileInputRef}
            type="file"
            accept=".db,application/x-sqlite3"
            style={{ display: 'none' }}
            onChange={handleDbRestoreFileChange}
          />
        </div>
      </section>

      <PunchDeviceManager auth={auth} />

      {importFile && importPreview && (
        <ImportDialog
          file={importFile}
          preview={importPreview}
          onClose={() => {
            setImportFile(null);
            setImportPreview(null);
          }}
          onApply={handleApply}
          applying={applying}
        />
      )}

      {showGuide && (
        <SettingsGuideModal
          onClose={() => setShowGuide(false)}
        />
      )}
    </div>
  );
}
