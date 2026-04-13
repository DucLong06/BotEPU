"""EPU student portal scraper — login, schedule, and grade extraction.

Handles ASP.NET form auth with __VIEWSTATE, AjaxPro calls for CAPTCHA
and encryption key, plus HTML table parsing for schedule/grade data.

Portal URLs discovered:
- XemLichHoc.aspx — full semester schedule (table-lich_hoc tables)
- LichHocLichThiTuan.aspx — weekly schedule grid
- XemLichThi.aspx — exam schedule
- Xemdiem.aspx — grades (tblKetQuaHocTap table)
"""

import hashlib
import json
import logging
import re
import time
from dataclasses import asdict, dataclass

import requests
from bs4 import BeautifulSoup

from src.captcha_solver import solve_captcha, verify_captcha_md5 as _verify_md5
from src.crypto_utils import encrypt_password, md5_hash

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
}
_TIMEOUT = 30
_MAX_RETRIES = 3
_MAX_CAPTCHA_ATTEMPTS = 10


@dataclass
class ScheduleEntry:
    """A single class session from the weekly schedule grid."""
    date: str              # "18/04/2026"
    day_of_week: str       # "Thứ 7"
    session: str           # "SÁNG" / "CHIỀU" / "TỐI"
    subject_code: str      # "030100495601"
    subject: str           # "Điện toán đám mây và ứng dụng (LT)"
    periods: str           # "1-14"
    room: str              # "A306"
    teacher: str = ""      # "Lê Hoàn" (enriched from semester schedule)


@dataclass
class GradeEntry:
    """A single grade record. 15 columns in portal table."""
    semester: str          # "HK1 (2025-2026)"
    subject_name: str      # "Trí tuệ nhân tạo nâng cao"
    subject_code: str      # "030100495402"
    credits: str           # "3"
    regular_scores: str    # "9.00 | 8.50" (TX1-TX4 combined)
    midterm_avg: str       # "0.00"
    final_score: str       # "7.00" (best of 2 attempts)
    total: str             # "4.90"
    grade_letter: str      # "[D - ]"
    note: str              # "( Học lại )"


class EPUPortalScraper:
    """Scraper for sinhvien.epu.edu.vn (ASC.VN-based student portal)."""

    def __init__(self, portal_url: str, student_id: str, password: str):
        self.portal_url = portal_url.rstrip("/")
        self.student_id = student_id
        self.password = password
        self.session = requests.Session()
        self.session.headers.update(_HEADERS)
        self._logged_in = False

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Make request with retry and timeout."""
        kwargs.setdefault("timeout", _TIMEOUT)
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                resp = self.session.request(method, url, **kwargs)
                resp.raise_for_status()
                return resp
            except requests.RequestException as e:
                logger.warning("Request attempt %d/%d failed: %s", attempt, _MAX_RETRIES, e)
                if attempt == _MAX_RETRIES:
                    raise
                time.sleep(attempt * 5)
        raise RuntimeError("Unreachable")

    def _extract_viewstate(self, html: str) -> dict[str, str]:
        """Extract ASP.NET hidden fields from HTML."""
        soup = BeautifulSoup(html, "html.parser")
        fields = {}
        for name in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"):
            tag = soup.find("input", {"name": name})
            if tag:
                fields[name] = tag.get("value", "")
        return fields

    def _get_captcha(self) -> tuple[str, str]:
        """Solve CAPTCHA via OCR with MD5 verification."""
        ajax_url = f"{self.portal_url}/ajaxpro/AjaxConfirmImage,PMT.Web.PhongDaoTao.ashx"

        for attempt in range(1, _MAX_CAPTCHA_ATTEMPTS + 1):
            resp = self._request("POST", ajax_url, headers={
                "X-AjaxPro-Method": "CreateConfirmImage",
                "Content-Type": "application/json",
            }, data="{}")

            result = self._parse_ajaxpro_response(resp.text)
            if not result or len(result) < 2:
                logger.warning("Invalid CAPTCHA response")
                continue

            image_path, expected_md5 = result[0], result[1]

            # Build image URL
            if image_path.startswith("/"):
                image_url = f"{self.portal_url}{image_path}"
            elif image_path.startswith("http"):
                image_url = image_path
            else:
                image_url = f"{self.portal_url}/{image_path}"

            img_resp = self._request("GET", image_url)
            candidates = solve_captcha(img_resp.content)

            matched = _verify_md5(candidates, expected_md5)
            if matched:
                logger.info("CAPTCHA solved on attempt %d: '%s'", attempt, matched)
                return matched, expected_md5

            logger.warning("CAPTCHA mismatch attempt %d/%d: %s", attempt, _MAX_CAPTCHA_ATTEMPTS, candidates)

        raise RuntimeError(f"Failed to solve CAPTCHA after {_MAX_CAPTCHA_ATTEMPTS} attempts")

    def _get_private_key(self) -> str:
        """Fetch student-specific encryption key via AjaxPro."""
        ajax_url = f"{self.portal_url}/ajaxpro/AjaxCommon,PMT.Web.PhongDaoTao.ashx"
        resp = self._request("POST", ajax_url, headers={
            "X-AjaxPro-Method": "GetPrivateKey",
            "Content-Type": "application/json",
        }, data=json.dumps({"salt": self.student_id}))

        result = self._parse_ajaxpro_response(resp.text)
        if not result:
            raise RuntimeError("Failed to get private key")
        return str(result)

    @staticmethod
    def _parse_ajaxpro_response(text: str):
        """Parse AjaxPro response: /*{"value":...}*/ or raw JSON."""
        cleaned = text.strip()
        if cleaned.startswith("/*") and cleaned.endswith("*/"):
            cleaned = cleaned[2:-2].strip()
        if cleaned.startswith(";"):
            cleaned = cleaned[1:].strip()
        try:
            data = json.loads(cleaned)
            return data.get("value", data)
        except (json.JSONDecodeError, AttributeError):
            return None

    def login(self) -> bool:
        """Full login flow: viewstate -> CAPTCHA -> encrypt -> POST."""
        try:
            login_url = f"{self.portal_url}/Default.aspx"
            resp = self._request("GET", login_url)
            viewstate = self._extract_viewstate(resp.text)

            captcha_text, captcha_md5 = self._get_captcha()
            private_key = self._get_private_key()
            encrypted_pw = encrypt_password(self.password, private_key)
            md5_pw = md5_hash(self.password)

            form_data = {
                **viewstate,
                "ctl00$ucRight1$txtMaSV": self.student_id,
                "ctl00$ucRight1$txtMatKhau": encrypted_pw,
                "ctl00$ucRight1$txtEncodeMatKhau": md5_pw,
                "ctl00$ucRight1$txtSercurityCode": captcha_text,
                "txtSecurityCodeValue": captcha_md5,
                "ctl00$ucRight1$btnLogin": "Đăng nhập",
            }

            resp = self._request("POST", login_url, data=form_data)

            if "btnLogout" in resp.text or "Đăng xuất" in resp.text:
                self._logged_in = True
                logger.info("Login successful")
                return True

            logger.error("Login failed")
            return False
        except Exception as e:
            logger.error("Login error: %s", e)
            return False

    def get_weekly_schedule(self, target_date: str | None = None) -> list[ScheduleEntry]:
        """Scrape weekly schedule from LichHocLichThiTuan.aspx.

        This is the ACCURATE schedule (vs tentative semester schedule).
        Each cell contains: code + subject + periods + room.

        Args:
            target_date: Date string DD-MM-YYYY to navigate to, or None for current week.
        """
        if not self._logged_in:
            raise RuntimeError("Not logged in")

        url = f"{self.portal_url}/LichHocLichThiTuan.aspx"
        resp = self._request("GET", url)

        # Navigate to target date if specified
        if target_date:
            vs = self._extract_viewstate(resp.text)
            form_data = {
                **vs,
                "__EVENTTARGET": "",
                "__EVENTARGUMENT": "",
                "ctl00$ContentPlaceHolder$rLoaiLich": "-1",
                "ctl00$ContentPlaceHolder$txtDate": target_date,
                "ctl00$ContentPlaceHolder$btnNgayChon": "Button",
            }
            resp = self._request("POST", url, data=form_data)

        return self._parse_weekly_grid(resp.text)

    def _parse_weekly_grid(self, html: str) -> list[ScheduleEntry]:
        """Parse the weekly schedule grid table."""
        soup = BeautifulSoup(html, "html.parser")
        entries = []

        # Find the 4-row grid: header + SÁNG + CHIỀU + TỐI
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) != 4:
                continue
            header_cells = rows[0].find_all(["th", "td"])
            if not header_cells or "Ca học" not in header_cells[0].get_text():
                continue

            # Parse header dates: "Thứ 213/04/2026" -> ("Thứ 2", "13/04/2026")
            day_dates = []
            for cell in header_cells[1:]:
                raw = cell.get_text(strip=True)
                # Split day name from date (date is last 10 chars DD/MM/YYYY)
                date_str = raw[-10:]
                day_name = raw[:-10]
                day_dates.append((day_name, date_str))

            # Parse each session row
            # Session label is in <th> (e.g. SÁNG/CHIỀU/TỐI), 7 data columns are <td>
            for row in rows[1:]:
                th = row.find("th")
                session = th.get_text(strip=True) if th else ""
                data_cells = row.find_all("td")
                if not data_cells:
                    continue

                for col_idx, cell in enumerate(data_cells):
                    if col_idx >= len(day_dates):
                        break
                    text = cell.get_text(strip=True)
                    if not text:
                        continue

                    # Cell format: "030100495601Điện toán đám mây... (LT)Tiết:1-14Phòng:A306"
                    day_name, date_str = day_dates[col_idx]
                    parsed = self._parse_schedule_cell(text, day_name, date_str, session)
                    entries.extend(parsed)

            break  # Found the grid

        logger.info("Parsed %d weekly schedule entries", len(entries))
        return entries

    @staticmethod
    def _parse_schedule_cell(text: str, day: str, date: str, session: str) -> list[ScheduleEntry]:
        """Parse a weekly grid cell that may contain multiple classes.

        Cell format: '030100495601Điện toán đám mây và ứng dụng (LT)Tiết:1-14Phòng:A306'
        Multiple classes are concatenated in the same cell.
        """
        entries = []
        # Split by subject code pattern (12+ digits at start of each entry)
        parts = re.split(r"(?=\d{12})", text)

        for part in parts:
            part = part.strip()
            if not part:
                continue

            # Extract code (first 12 digits)
            code_match = re.match(r"(\d{12})(.*)", part)
            if not code_match:
                continue

            code = code_match.group(1)
            rest = code_match.group(2)

            # Extract periods: "Tiết:1-14" or "Tiết:11->13"
            period_match = re.search(r"Tiết:([0-9\->]+)", rest)
            periods = period_match.group(1) if period_match else ""

            # Extract room: "Phòng:A306"
            room_match = re.search(r"Phòng:(\S+)", rest)
            room = room_match.group(1) if room_match else ""

            # Subject = everything between code and "Tiết:"
            subject = rest
            if period_match:
                subject = rest[:period_match.start()]
            subject = subject.strip()

            entries.append(ScheduleEntry(
                date=date,
                day_of_week=day,
                session=session,
                subject_code=code,
                subject=subject,
                periods=periods,
                room=room,
            ))

        return entries

    def get_teacher_map(self) -> dict[str, str]:
        """Build subject_code -> teacher name mapping from semester schedule.

        The semester schedule (XemLichHoc.aspx) has teacher info
        that the weekly schedule grid lacks.
        """
        if not self._logged_in:
            raise RuntimeError("Not logged in")

        resp = self._request("GET", f"{self.portal_url}/XemLichHoc.aspx")
        soup = BeautifulSoup(resp.text, "html.parser")
        mapping = {}

        for table in soup.find_all("table", class_="table-lich_hoc"):
            for row in table.find_all("tr"):
                cells = row.find_all("td")
                if len(cells) >= 4:
                    code = cells[0].get_text(strip=True)
                    teacher = cells[3].get_text(strip=True)
                    if code and teacher:
                        mapping[code] = teacher

        logger.info("Built teacher map: %d entries", len(mapping))
        return mapping

    def enrich_schedule(self, entries: list[ScheduleEntry]) -> list[ScheduleEntry]:
        """Add teacher info to weekly schedule entries using semester data."""
        teacher_map = self.get_teacher_map()
        for entry in entries:
            teacher = teacher_map.get(entry.subject_code, "")
            entry.teacher = teacher
        return entries

    def get_semester_schedule(self) -> list[dict]:
        """Scrape full semester schedule from XemLichHoc.aspx.

        Returns list of dicts with all class sessions for the semester.
        Richer info than weekly view: includes teacher, date range.
        """
        if not self._logged_in:
            raise RuntimeError("Not logged in")

        resp = self._request("GET", f"{self.portal_url}/XemLichHoc.aspx")
        soup = BeautifulSoup(resp.text, "html.parser")
        entries = []

        detail_tbl = soup.find("table", id="detailTbl")
        if not detail_tbl:
            return entries

        current_day = ""
        current_session = ""

        for row in detail_tbl.find_all("tr")[1:]:
            cells = row.find_all("td", recursive=False)
            if not cells:
                continue

            cell_idx = 0
            first_text = cells[0].get_text(strip=True)
            if first_text.startswith("Thứ") or first_text == "Chủ nhật":
                current_day = first_text
                cell_idx = 1

            if cell_idx < len(cells):
                session_text = cells[cell_idx].get_text(strip=True)
                if session_text in ("Sáng", "Chiều", "Tối"):
                    current_session = session_text

            for lich_tbl in row.find_all("table", class_="table-lich_hoc"):
                for lich_row in lich_tbl.find_all("tr"):
                    lich_cells = lich_row.find_all("td")
                    if len(lich_cells) >= 6:
                        entries.append({
                            "day": current_day,
                            "session": current_session,
                            "code": lich_cells[0].get_text(strip=True),
                            "subject": lich_cells[1].get_text(strip=True),
                            "periods": lich_cells[2].get_text(strip=True),
                            "teacher": lich_cells[3].get_text(strip=True),
                            "room": lich_cells[4].get_text(strip=True),
                            "date_range": lich_cells[5].get_text(strip=True),
                        })

        logger.info("Parsed %d semester schedule entries", len(entries))
        return entries

    # Keep old method as fallback
    def get_schedule(self) -> list[ScheduleEntry]:
        """Alias for get_weekly_schedule (current week)."""
        return self.get_weekly_schedule()

    def get_grades(self) -> list[GradeEntry]:
        """Scrape grades from Xemdiem.aspx.

        Grade table (tblKetQuaHocTap) structure:
        Row 0-1: Headers (STT, Tên môn học, Mã lớp, TC, Thường xuyên x4,
                 TB Thường kỳ, Được dự thi, Kết thúc x2, Điểm TK, Xếp loại, Ghi chú)
        Row with colspan=15: Semester header "HK1 (2025-2026)"
        Data rows: 15 cells each
        """
        if not self._logged_in:
            raise RuntimeError("Not logged in")

        resp = self._request("GET", f"{self.portal_url}/Xemdiem.aspx")
        soup = BeautifulSoup(resp.text, "html.parser")
        entries = []

        table = soup.find("table", class_="tblKetQuaHocTap")
        if not table:
            logger.warning("No grades table found")
            return entries

        current_semester = ""
        for row in table.find_all("tr")[2:]:  # Skip 2 header rows
            cells = row.find_all("td")

            # Semester header row (single cell with colspan)
            if len(cells) == 1:
                text = cells[0].get_text(strip=True)
                if text.startswith("HK") or "20" in text:
                    current_semester = text
                continue

            # Data rows have 15 cells:
            # 0:STT 1:Name 2:Code 3:Credits 4-7:TX1-4 8:MidtermAvg
            # 9:CanTakeExam 10:Final1 11:Final2 12:Total 13:GradeLetter 14:Note
            if len(cells) < 13:
                continue

            # Combine regular scores (TX1-TX4), filtering empty
            tx_scores = [cells[i].get_text(strip=True) for i in range(4, 8) if cells[i].get_text(strip=True)]
            # Best final score (attempt 1 or 2)
            f1 = cells[10].get_text(strip=True) if len(cells) > 10 else ""
            f2 = cells[11].get_text(strip=True) if len(cells) > 11 else ""
            final = f2 if f2 else f1

            entries.append(GradeEntry(
                semester=current_semester,
                subject_name=cells[1].get_text(strip=True),
                subject_code=cells[2].get_text(strip=True),
                credits=cells[3].get_text(strip=True),
                regular_scores=" | ".join(tx_scores) if tx_scores else "",
                midterm_avg=cells[8].get_text(strip=True),
                final_score=final,
                total=cells[12].get_text(strip=True) if len(cells) > 12 else "",
                grade_letter=cells[13].get_text(strip=True) if len(cells) > 13 else "",
                note=cells[14].get_text(strip=True) if len(cells) > 14 else "",
            ))

        logger.info("Parsed %d grade entries", len(entries))
        return entries

    def get_exam_schedule(self) -> list[dict]:
        """Scrape exam schedule from XemLichThi.aspx.

        Submits search form for each available semester.
        Returns empty list if no exams scheduled.
        """
        if not self._logged_in:
            raise RuntimeError("Not logged in")

        url = f"{self.portal_url}/XemLichThi.aspx"
        resp = self._request("GET", url)
        soup = BeautifulSoup(resp.text, "html.parser")

        select = soup.find("select", {"name": "ctl00$ContentPlaceHolder$cboHocKy3"})
        if not select:
            return []

        entries = []
        for opt in select.find_all("option"):
            val = opt.get("value", "")
            if val == "-1":
                continue

            vs = self._extract_viewstate(resp.text)
            form_data = {
                **vs,
                "ctl00$ContentPlaceHolder$cboHocKy3": val,
                "ctl00$ContentPlaceHolder$RadioButtonList1": "-1",
                "ctl00$ContentPlaceHolder$btnSearch": "Xem lịch thi",
            }
            resp2 = self._request("POST", url, data=form_data)
            soup2 = BeautifulSoup(resp2.text, "html.parser")

            # Parse exam result tables
            for table in soup2.find_all("table", class_="grid-color2"):
                rows = table.find_all("tr")
                if len(rows) < 2:
                    continue
                for row in rows[1:]:
                    cells = row.find_all("td")
                    if len(cells) >= 5:
                        entries.append({
                            "semester": opt.get_text(strip=True),
                            "subject": cells[1].get_text(strip=True),
                            "date": cells[2].get_text(strip=True),
                            "time": cells[3].get_text(strip=True),
                            "room": cells[4].get_text(strip=True),
                        })

            # Update viewstate for next request
            resp = resp2

        logger.info("Parsed %d exam entries", len(entries))
        return entries


def hash_entries(entries: list) -> str:
    """Generate MD5 hash of entries for change detection."""
    data = json.dumps([asdict(e) for e in entries], sort_keys=True, ensure_ascii=False)
    return hashlib.md5(data.encode("utf-8")).hexdigest()
