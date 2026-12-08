"""アラート確認・解除 API およびアラート境界値判定のテスト。"""

from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from kint.models.attendance import Attendance, AttendanceAlertAcknowledgment
from tests.test_attendance_summary import _create_user, _login


@pytest.mark.asyncio
async def test_alert_acknowledgment(client: AsyncClient, session) -> None:
    # テストユーザー（管理者と一般従業員）を作成
    admin = await _create_user(
        session,
        id="admin_user",
        name="管理者",
        full_name="Admin User",
        email="admin@example.com",
        role="admin",
    )
    emp = await _create_user(
        session,
        id="emp_user",
        name="一般社員",
        full_name="Employee User",
        email="emp@example.com",
        role="employee",
    )

    admin_token = await _login(client, "admin_user")
    emp_token = await _login(client, "emp_user")

    # 1. アラートを確認済みにするテスト
    payload = {"date": "2026-05-15", "rule_id": "test_rule"}

    # 一般従業員がやろうとすると403になる
    response = await client.post(
        f"/api/v1/attendance/{emp.id}/alerts/acknowledge",
        json=payload,
        headers={"Authorization": f"Bearer {emp_token}"},
    )
    assert response.status_code == 403

    # 管理者が実行すると成功する (204)
    response = await client.post(
        f"/api/v1/attendance/{emp.id}/alerts/acknowledge",
        json=payload,
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert response.status_code == 204

    # DBにレコードが追加されていることを検証
    stmt = select(AttendanceAlertAcknowledgment).where(
        AttendanceAlertAcknowledgment.user_id == emp.id,
        AttendanceAlertAcknowledgment.date == date(2026, 5, 15),
        AttendanceAlertAcknowledgment.rule_id == "test_rule",
    )
    result = await session.execute(stmt)
    ack = result.scalar_one_or_none()
    assert ack is not None
    assert ack.acknowledged_by_user_id == admin.id

    # 2. アラートの確認を解除するテスト
    response = await client.request(
        "DELETE",
        f"/api/v1/attendance/{emp.id}/alerts/acknowledge",
        json=payload,
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert response.status_code == 204

    # DBからレコードが削除されていることを検証
    result = await session.execute(stmt)
    ack = result.scalar_one_or_none()
    assert ack is None


@pytest.mark.asyncio
async def test_daily_and_weekly_alert_float_precision_boundary(
    client: AsyncClient, session
) -> None:
    """5分刻み勤務の合算が境界値 (6:00 / 18:00) ちょうどのとき浮動小数点誤差で誤発火しないこと。"""
    emp = await _create_user(
        session,
        id="emp_precision",
        name="境界テスト",
        full_name="Precision Test",
        email="precision@example.com",
        role="employee",
    )
    emp_token = await _login(client, "emp_precision")

    def add_manual(
        att_id: str, d: date, start_hour: int, start_min: int, duration_mins: int
    ) -> None:
        start_dt = datetime(d.year, d.month, d.day, start_hour, start_min, tzinfo=UTC)
        end_dt = start_dt + timedelta(minutes=duration_mins)
        session.add(
            Attendance(
                id=att_id,
                user_id=emp.id,
                work_date=d,
                check_in=start_dt,
                check_out=end_dt,
                work_start=start_dt,
                work_end=end_dt,
                is_manual_work_time=True,
                source="admin_manual",
            )
        )

    # 日次境界: 10分 + 250分 + 100分 = 360分 (6:00ちょうど、float加算では 6.000000000000001)
    add_manual("d_eq_1", date(2026, 5, 1), 0, 0, 10)
    add_manual("d_eq_2", date(2026, 5, 1), 1, 0, 250)
    add_manual("d_eq_3", date(2026, 5, 1), 6, 0, 100)

    # 日次超過: 10分 + 250分 + 105分 = 365分 (6:05)
    add_manual("d_over_1", date(2026, 5, 2), 0, 0, 10)
    add_manual("d_over_2", date(2026, 5, 2), 1, 0, 250)
    add_manual("d_over_3", date(2026, 5, 2), 6, 0, 105)

    # 週次境界 (2026-05-04 月 〜 2026-05-10 日):
    # 375分(6:15) + 590分(9:50) + 115分(1:55) = 1080分 (18:00ちょうど、floatでは誤差が出る)
    add_manual("w_eq_1", date(2026, 5, 4), 0, 0, 375)
    add_manual("w_eq_2", date(2026, 5, 5), 0, 0, 590)
    add_manual("w_eq_3", date(2026, 5, 6), 0, 0, 115)

    # 週次超過 (2026-05-11 月 〜 2026-05-17 日):
    # 375分(6:15) + 590分(9:50) + 120分(2:00) = 1085分 (18:05)
    add_manual("w_over_1", date(2026, 5, 11), 0, 0, 375)
    add_manual("w_over_2", date(2026, 5, 12), 0, 0, 590)
    add_manual("w_over_3", date(2026, 5, 13), 0, 0, 120)

    await session.commit()

    resp = await client.get(
        f"/api/v1/attendance/monthly?year_month=2026-05&user_id={emp.id}",
        headers={"Authorization": f"Bearer {emp_token}"},
    )
    assert resp.status_code == 200
    days = {d["work_date"]: d for d in resp.json()["days"]}

    # 5/1 は 6:00 ちょうどなので 6時間超過 (default-3) は発火しない（5時間超過は発火）
    day_eq_rule_ids = {a["rule_id"] for a in days["2026-05-01"]["daily_alerts"]}
    assert "default-3" not in day_eq_rule_ids
    assert "default-4" in day_eq_rule_ids

    # 5/2 は 6:05 なので 6時間超過 (default-3) が発火する
    day_over_rule_ids = {a["rule_id"] for a in days["2026-05-02"]["daily_alerts"]}
    assert "default-3" in day_over_rule_ids

    # 5/4〜5/10 の週は 18:00 ちょうどなので 18時間超過 (default-6) は発火しない
    week_eq_rule_ids = {a["rule_id"] for a in days["2026-05-10"]["weekly_alerts"]}
    assert "default-6" not in week_eq_rule_ids

    # 5/11〜5/17 の週は 18:05 なので 18時間超過 (default-6) が発火する
    week_over_rule_ids = {a["rule_id"] for a in days["2026-05-17"]["weekly_alerts"]}
    assert "default-6" in week_over_rule_ids
