import numpy as np 
import openpyxl # excel read library
import datetime
import pytz
import requests
from html import escape
from telethon import Button, types
import handlers.db as db
import re
from course_classification import classify, format_course, load_classifications, select_subgroup, viewer_subgroup
from schedule_groups import extract_schedule_groups, normalize_schedule_version


import time
from collections import defaultdict
last_command_time = defaultdict(float)
messages_per_minute = defaultdict(list)
COMMAND_COOLDOWN = 1 # seconds
MAX_MESSAGES_PER_MINUTE = 5 # messages

moldova_tz = pytz.timezone('Europe/Chisinau')
time_zone = pytz.timezone('Europe/Chisinau')
#logs
import logging
class ColoredFormatter(logging.Formatter):
    COLORS = {
        'DEBUG': '\033[94m',  # Blue
        'INFO': '\033[92m',   # Green
        'WARNING': '\033[93m', # Yellow
        'ERROR': '\033[91m',   # Red
        'CRITICAL': '\033[91m\033[1m', # Bold Red
        'RESET': '\033[0m'    # Reset color
    }

    def format(self, record):
        # Format without the levelname, which we'll add separately with color
        formatter = logging.Formatter(
            '%(asctime)s.%(msecs)03d | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        
        # Get the log message without the level
        log_message = formatter.format(record)
        
        # Add the colored level tag
        colored_level = f"{self.COLORS.get(record.levelname, self.COLORS['RESET'])}[{record.levelname}]{self.COLORS['RESET']}"
        
        # Insert the colored level at the position after the timestamp
        parts = log_message.split(' | ', 1)
        if len(parts) == 2:
            return f"{parts[0]} | {colored_level} {parts[1]}"
        return log_message

# Create formatters - one with color for console, one without for file
file_formatter = logging.Formatter(
    '%(asctime)s.%(msecs)03d | [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S'
)
console_formatter = ColoredFormatter(
    '%(asctime)s.%(msecs)03d | [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

# Create handlers
date = datetime.datetime.now(time_zone).strftime("%d_%m_%y")

import os
# Determine log directory (relative to this file, assuming src/functions.py -> root/logs)
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
log_dir = os.path.join(project_root, "logs")

# Ensure logs directory exists
try:
    os.makedirs(log_dir, exist_ok=True)
except Exception as e:
    print(f"Warning: Could not create/access absolute log path {log_dir}: {e}")
    # Fallback to local logs dir
    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)

try:
    file_handler = logging.FileHandler(f"{log_dir}/orarbot_{date}.log")
    file_handler.setFormatter(file_formatter)
except Exception as e:
    print(f"Error creating log file in {log_dir}: {e}")
    # Fallback to a null handler if file can't be created
    file_handler = logging.NullHandler()

console_handler = logging.StreamHandler()
console_handler.setFormatter(console_formatter)

# Configure the root logger
logging.basicConfig(
    level=logging.INFO,
    handlers=[file_handler, console_handler]
)

logging.Formatter.converter = lambda *args: \
    datetime.datetime.now(time_zone).timetuple()

is_even = (datetime.datetime.now(moldova_tz)).isocalendar().week % 2

#hours
hours =   [
    ["8.00-9.30"],
    ["9.45-11.15"],
    ["11.30-13.00"],
    ["13.30-15.00"],
    ["15.15-16.45"],
    ["17.00-18.30"],
    ["18.45-20.15"]
]

from clock_emoji import clock_face, current_pair_index, pair_index_label


#week days
week_days = {
    0 : "Luni",
    1 : "Marţi",
    2 : "Miercuri",
    3 : "Joi",
    4 : "Vineri",
    5 : "Sâmbătă",
    6 : "Duminica"
}

schedule_column_start = 3

cur_group = "TI-241" #initialise current group

#cache
day_row_start_cache = {}  #cache for row start by day name and schedule
daily_schedule_cache = {}  #cache for daily schedules
cell_value_cache = {}  #cache for cell values
next_course_cache = {} #cache for next course
orele_cache = {} #cache for hours
schedule_groups_cache = {} #cache for schedule and groups
daily_courses_cache = {}
classifications_by_schedule = {}

def send_logs(message, type):
    if type =='info':
        logging.info(message)
    elif type =='warning':
        logging.warning(message)
    elif type =='error':
        logging.error(message)
    elif type =='critical':
        logging.critical(message)
    else: 
        logging.info(message)

# Moved down because of circular import with localization.py
from localization import get_text, get_week_days, get_week_days_short, DEFAULT_LANG

#open the excel files
for i in range(1, 5):
    try:
        wb = openpyxl.load_workbook(f'schedules/orar{i}.xlsx', data_only=True)
        globals()[f"schedule{i}"] = wb[wb.sheetnames[0]]
    except Exception as e:
        send_logs(f"Error loading orar{i}.xlsx: {e}", 'error')
        globals()[f"schedule{i}"] = openpyxl.Workbook().active

#group lists
for i in range(1, 5):
    try:
        globals()[f"groups{i}"] = extract_schedule_groups(
            globals()[f"schedule{i}"], schedule_column_start
        )
        send_logs(f"Extracted {len(globals()[f'groups{i}'])} groups from schedule{i}", 'info')
    except Exception as e:
        send_logs(f"Error extracting groups from schedule{i}: {e}", 'error')
        globals()[f"groups{i}"] = []

for i in range(1, 5):
    classifications_by_schedule[id(globals()[f"schedule{i}"])] = load_classifications(f"schedules/orar{i}.xlsx")

def get_local_schedule_versions():
    versions = {}
    for i in range(1, 5):
        if not globals().get(f"groups{i}"):
            versions[i] = None
            send_logs(f"Local schedule{i} version: missing", 'info')
            continue
        try:
            version_cell = globals()[f"schedule{i}"].cell(row=1, column=1).value
            version = normalize_schedule_version(version_cell)
            versions[i] = version
            send_logs(f"Local schedule{i} version: {version}", 'info')
        except Exception as e:
            send_logs(f"Error reading version from schedule{i}: {e}", 'error')
            versions[i] = None
    return versions

def reminder_eligible(user, *, selection=None):
    if not user or user.get('noti') != 1 or user.get('ban') == 1:
        return False
    if user.get('delivery_status') not in ('unknown', 'delivered'):
        return False
    if selection is not None and any(user.get(field) != selection.get(field)
                                     for field in ('group_n', 'year_s', 'subgrupa')):
        return False
    try:
        get_schedule_and_groups(user.get('group_n'), user.get('year_s'))
    except (ValueError, TypeError):
        return False
    return True


def get_schedule_and_groups(cur_group, study_year=None):
    matches = [year for year in range(1, 5)
               if cur_group and cur_group in globals().get(f"groups{year}", [])]
    try:
        selected = int(study_year) if study_year is not None else None
    except (TypeError, ValueError, OverflowError):
        selected = None
    if selected in matches:
        year = selected
    elif len(matches) == 1:
        year = matches[0]
    else:
        raise ValueError("Select your year and group again")
    key = (year, cur_group)
    if key not in schedule_groups_cache:
        schedule_groups_cache[key] = globals()[f"schedule{year}"], globals()[f"groups{year}"]
    return schedule_groups_cache[key]

#get value from a cell even if it's a merged cell
merged_cell_ranges = {}  # cache merged cell ranges
def get_merged_cell_ranges(sheet):
    global merged_cell_ranges
    if sheet not in merged_cell_ranges:
        merged_cell_ranges[sheet] = {(r.min_row, r.min_col): r for r in sheet.merged_cells.ranges}
    return merged_cell_ranges[sheet]
def getMergedCellVal(sheet, cell):
    cell_key = (id(sheet), cell.row, cell.column)
    if cell_key in cell_value_cache:
        return cell_value_cache[cell_key]
    
    merged_ranges = get_merged_cell_ranges(sheet)
    row, col = cell.row, cell.column
    
    for (r_min, c_min), rng in merged_ranges.items():
        if r_min <= row <= rng.max_row and c_min <= col <= rng.max_col:
            value = sheet.cell(rng.min_row, rng.min_col).value
            # Cache the value
            cell_value_cache[cell_key] = value
            return value
    
    value = cell.value
    cell_value_cache[cell_key] = value
    return value

# Web-view buttons require Telethon 1.45.0 or newer.
def simu_button():
    return types.KeyboardButton("SIMU📚", types.ButtonTypeSimpleWebView("https://simu.utm.md/students/"))

def build_bot_kb(lang):
    return [[
        Button.text(get_text(lang, "btn_orar"), resize=True),
        simu_button(),
        types.KeyboardButton(get_text(lang, 'btn_web'), types.ButtonTypeSimpleWebView("https://fcim.utm.md/procesul-de-studii/orar")),
    ]]

def button_grid(buttons, butoane_rand):
    grid = []
    row = []
    for button in buttons:
        if button.text == "Back":
            if row:
                grid.append(row)
            row = [button]
        else:
            row.append(button)
        if len(row) != butoane_rand:
            continue
        grid.append(row)
        row = []
    if row:
        grid.append(row)
    return grid

#get daily schedule
def print_day(week_day, cur_group, is_even, subgrupa, lang=DEFAULT_LANG, now_pair=None, *, study_year=None, emoji=True):
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    if cur_group not in groups:
        return ""
    col_gr = groups.index(cur_group) + schedule_column_start  # column with the selected group
    return print_daily(schedule, is_even, col_gr, week_day, subgrupa, lang, now_pair, emoji=emoji)

def get_daily_courses(schedule, is_even, col_gr, week_day, subgrupa):
    #subgrupa - 0/1/2
    try:
        subgrupa = int(subgrupa)
    except (ValueError, TypeError):
        subgrupa = 0
        
    subgrupa = viewer_subgroup(subgrupa, is_even)

    cache_key = (id(schedule), is_even, col_gr, week_day, subgrupa)
    if cache_key in daily_courses_cache:
        return daily_courses_cache[cache_key]

    day_sch = []
    seen = set() 
    # Workbook sheets always use the legacy Romanian spellings.
    day_name = week_days[week_day]
    
    #find row start in cache
    schedule_day_key = (id(schedule), day_name, is_even)
    if schedule_day_key in day_row_start_cache:
        row_start = day_row_start_cache[schedule_day_key]
    else:
        for i in range(1, schedule.max_row + 1):
            if day_name != getMergedCellVal(schedule, schedule.cell(row=i, column=1)):
                continue
            row_start = i
            #cache row start
            day_row_start_cache[schedule_day_key] = row_start
            break
        else:
            daily_courses_cache[cache_key] = []
            return []
    
    
    orele_key = (id(schedule), row_start)
    if orele_key in orele_cache:
        orele = orele_cache[orele_key]
    else:
        orele = {i: getMergedCellVal(schedule, schedule.cell(row=i, column=2)) 
                for i in range(row_start, row_start + 14)}
        orele_cache[orele_key] = orele
    #extract the daily schedule
    for i in range(row_start, row_start + 13):
        if orele[i] in seen:
            continue
        if is_even and orele.get(i + 1) == orele[i]:
            cell_value = getMergedCellVal(schedule, schedule.cell(row=i + 1, column=col_gr))
        else:
            cell_value = getMergedCellVal(schedule, schedule.cell(row=i, column=col_gr))
        day_sch.append(cell_value)
        seen.add(orele[i])

    courses = []
    for i, course in enumerate(day_sch):
        if course is None or course == "":
            continue
        if isinstance(course, float) and np.isnan(course):
            continue
        course = select_subgroup(course, subgrupa)
        if course:
            courses.append((i + 1, course))
    daily_courses_cache[cache_key] = courses
    return courses


def display_time(slot):
    return str(slot).replace(".", ":").replace("-", "–")


def format_pair(index, course, classified, subgrupa, is_even, lang=DEFAULT_LANG, now_pair=None, *, emoji=True):
    return get_text(
        lang, "pair_format", index=pair_index_label(index, now_pair if emoji else None),
        course=format_course(course, classified, subgrupa, is_even, emoji=emoji,
                             subject_bold=True),
        time=display_time(hours[index - 1][0]),
    )


def emoji_preview(lang, enabled):
    from course_classification import classify
    # Fixed illustrative subjects, never drawn from a user's selected group.
    samples = ((1, "c. Algebra liniară și geometria analitică\nExemplu A.\n3-3"),
               (2, "sem. ALGA\nExemplu A.\n101"),
               (3, "2) lab. CDE 0.5 gr.\nExemplu B.\n202"))
    text = get_text(lang, "emoji_on" if enabled else "emoji_off")
    text += "\n\n" + get_text(lang, "emoji_description")
    text += "\n" + get_text(lang, "emoji_example") + "\n"
    for index, raw in samples:
        text += format_pair(index, raw, {raw: classify(raw)}, 2,
                            0, lang, 2, emoji=enabled)
    return text


def format_hours(lang=DEFAULT_LANG, *, emoji=True):
    text = "<b>" + get_text(lang, "hours_title") + "</b>"
    for i, hour in enumerate(hours):
        text += f"\n\n#{i + 1} · {display_time(hour[0])}"
        if i == len(hours) - 1:
            continue
        duration = get_text(lang, "break_30" if i == 2 else "break_15")
        label = get_text(lang, "break_label", duration=duration)
        if emoji:
            label = ("🍽️ " if i == 2 else "☕ ") + label
        text += "\n" + label
    return text


def print_daily(schedule, is_even, col_gr, week_day, subgrupa, lang=DEFAULT_LANG, now_pair=None, *, emoji=True):
    # now_pair in the key keeps the hourglass out of cached text for other views.
    cache_key = (id(schedule), is_even, col_gr, week_day, subgrupa, lang, now_pair, emoji)
    if cache_key in daily_schedule_cache:
        return daily_schedule_cache[cache_key]
    classified = classifications_by_schedule.get(id(schedule), {})
    result = "".join(
        format_pair(index, course, classified, subgrupa, is_even, lang, now_pair, emoji=emoji)
        for index, course in get_daily_courses(schedule, is_even, col_gr, week_day, subgrupa)
    )
    daily_schedule_cache[cache_key] = result
    return result

def print_next_course(week_day, cur_group, is_even, course_index, subgrupa, lang=DEFAULT_LANG, *, study_year=None, emoji=True):
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    cache_key = (id(schedule), week_day, cur_group, is_even, course_index, subgrupa, lang, emoji)
    if cache_key in next_course_cache:
        return next_course_cache[cache_key]
    
    if cur_group in groups:
        col_gr = groups.index(cur_group) + schedule_column_start
        for index, course in get_daily_courses(schedule, is_even, col_gr, week_day, subgrupa):
            if index == course_index:
                body = format_course(course, classifications_by_schedule.get(id(schedule), {}),
                                     subgrupa, is_even, emoji=emoji)
                clock = (clock_face(hours[index - 1][0]) + " ") if emoji else ""
                result = f"\n<b>{body}</b>\n{get_text(lang, 'hour_label', time=hours[index - 1][0].replace('.', ':'), clock=clock)}"
                next_course_cache[cache_key] = result
                return result
    
    next_course_cache[cache_key] = ""
    return ""

def group_has_courses(cur_group, subgrupa, study_year=None):
    """True when the group has at least one course in either parity."""
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    col_gr = groups.index(cur_group) + schedule_column_start
    return any(
        get_daily_courses(schedule, parity, col_gr, day, subgrupa)
        for parity in (0, 1)
        for day in range(6)
    )


def date_has_courses(target_date, cur_group, subgrupa, study_year=None):
    parity = target_date.isocalendar().week % 2
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    col_gr = groups.index(cur_group) + schedule_column_start
    return bool(get_daily_courses(
        schedule, parity, col_gr, target_date.weekday(), subgrupa
    ))


def next_course_date(start_date, end_date, cur_group, subgrupa, study_year=None):
    """Scan from start_date through end_date, inclusive."""
    current = start_date
    while current <= end_date:
        if current.weekday() != 6 and date_has_courses(
            current, cur_group, subgrupa, study_year
        ):
            return current
        current += datetime.timedelta(days=1)
    return None


def week_view_days(target_date, cur_group, subgrupa, study_year=None):
    parity = target_date.isocalendar().week % 2
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    col_gr = groups.index(cur_group) + schedule_column_start
    days = [0, 1, 2, 3, 4]
    if get_daily_courses(schedule, parity, col_gr, 5, subgrupa):
        days.append(5)
    return days


def last_course_end(target_date, cur_group, subgrupa, study_year=None):
    parity = target_date.isocalendar().week % 2
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    col_gr = groups.index(cur_group) + schedule_column_start
    courses = get_daily_courses(
        schedule, parity, col_gr, target_date.weekday(), subgrupa
    )
    if not courses:
        return None
    last_index = courses[-1][0]
    end_text = hours[last_index - 1][0].split("-")[-1].strip()
    hour, minute = (int(part) for part in end_text.replace(".", ":").split(":"))
    return datetime.time(hour, minute)


# Optional "1)"/"2)" subgroup number, then an optional "c." / "sem." / "lab" type token.
COURSE_PREFIX = re.compile(r"(?i)^(?:[12]\)\s*)?(?:(c|sem|lab)(?:\.\s*|\s+|$))?")
COURSE_KIND_KEYS = {"c": "kind_lecture", "sem": "kind_seminar", "lab": "kind_lab"}
WEEK_KEYS = {-1: "schedule_previous_week", 0: "schedule_current_week", 1: "schedule_next_week"}


def slot_minutes(slot):
    """"8.00-9.30" -> (480, 570)."""
    return tuple(int(hour) * 60 + int(minute)
                 for hour, minute in (part.strip().split(".") for part in str(slot).split("-")))


def clock_text(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def course_blocks(raw, classified):
    """(subject, kind_key, details) for each class in one schedule cell."""
    item = classified.get(str(raw)) or classify(raw)
    if item["status"] == "classified":
        entries = [(entry["subject"], entry["rooms"] + entry["teachers"], entry.get("lab"))
                   for entry in item.get("entries", [item])]
    else:
        # ponytail: unparsed cells show line 1 as subject, the rest as details.
        lines = [line.strip() for line in str(raw).splitlines() if line.strip()]
        entries = [(lines[0], lines[1:], None)]
    blocks = []
    for subject, details, lab in entries:
        prefix = COURSE_PREFIX.match(subject)
        kind = "lab" if lab else (prefix.group(1) or "").lower()
        subject = " ".join(subject[prefix.end():].split()) or subject
        blocks.append((subject, COURSE_KIND_KEYS.get(kind), details))
    return blocks


def gap_text(minutes):
    return f"{minutes // 60}h{minutes % 60:02d}" if minutes % 60 else f"{minutes // 60}h"


def week_view_text(target_date, week_offset, cur_group, subgrupa, lang, now=None, *, study_year=None):
    """Day card: header, then two lines per class, long breaks and the running class."""
    schedule, groups = get_schedule_and_groups(cur_group, study_year)
    col_gr = groups.index(cur_group) + schedule_column_start
    courses = get_daily_courses(schedule, target_date.isocalendar().week % 2, col_gr,
                                target_date.weekday(), subgrupa)
    classified = classifications_by_schedule.get(id(schedule), {})
    is_today = now is not None and now.date() == target_date
    now_minutes = now.hour * 60 + now.minute if is_today else -1

    title = f"<b>{get_week_days(lang)[target_date.weekday()]}, {target_date:%d.%m}</b>"
    if is_today:
        title += " " + get_text(lang, "tag_today")
    subtitle = escape(cur_group)
    if week_offset in WEEK_KEYS:
        subtitle += " · " + get_text(lang, WEEK_KEYS[week_offset])
    parts = [f"{title}\n<i>{subtitle}</i>"]
    if not courses:
        parts.append(get_text(lang, "schedule_no_pairs"))

    previous_end = None
    for index, raw in courses:
        start, end = slot_minutes(hours[index - 1][0])
        if previous_end is not None and start - previous_end >= 60:
            parts.append(get_text(lang, "schedule_gap", duration=gap_text(start - previous_end)))
        previous_end = end
        blocks = course_blocks(raw, classified)
        for number, (subject, kind, details) in enumerate(blocks, 1):
            label = f"{number}) {subject}" if len(blocks) > 1 else subject
            line = f"<code>{clock_text(start)}–{clock_text(end)}</code> <b>{escape(label)}</b>"
            if kind:
                line += " " + get_text(lang, kind)
            running = start <= now_minutes < end
            if running:
                line += " " + get_text(lang, "tag_now")
            if details:
                line += "\n└ " + " · ".join(escape(detail) for detail in details)
            parts.append(f"<blockquote>{line}</blockquote>" if running else line)
    return "\n\n".join(parts)


def week_view_keyboard(lang, monday, days, selected_day):
    """Rows: ◀ week ▶ / day tabs / Azi. Callback data carries the Monday date, so no saved state."""
    def button(text, week_monday, day):
        return Button.inline(text, data=f"w:{week_monday.isoformat()}:{day}".encode())

    week = datetime.timedelta(days=7)
    last_day = monday + datetime.timedelta(days=days[-1])
    labels = get_week_days_short(lang)
    day_row = []
    for day in days:
        label = f"{labels[day]} {(monday + datetime.timedelta(days=day)).day}"
        day_row.append(button(f"• {label} •" if day == selected_day else label, monday, day))
    return [
        [button("◀", monday - week, selected_day),
         button(f"{monday:%d.%m} – {last_day:%d.%m}", monday, selected_day),
         button("▶", monday + week, selected_day)],
        day_row,
        [Button.inline(get_text(lang, "btn_today_short"), data=b"w:today")],
    ]

def get_next_course_time(now=None, after=None):
    now = now or datetime.datetime.now(moldova_tz)
    day = max(now.date(), after.astimezone(moldova_tz).date()) if after else now.date()
    while True:
        for index, hour in enumerate(hours, 1):
            clock = datetime.datetime.strptime(hour[0].split('-')[0], '%H.%M').time()
            course = moldova_tz.localize(datetime.datetime.combine(day, clock))
            target = course - datetime.timedelta(minutes=15)
            if target >= now and (after is None or target > after):
                return index, target
        day += datetime.timedelta(days=1)

def is_rate_limited(user_id):
    if user_id == 500303890:
        return False
    
    try:
        if db.locate_field("U"+str(user_id), "ban") == 1:
            return True
    except:
        pass

    current_time = time.time()
    minute_ago = current_time - 60

    messages = messages_per_minute.get(user_id, [])

    # Remove messages older than a minute
    if messages and messages[0] < minute_ago:
        messages = [t for t in messages if t > minute_ago]
    
    # Add current message timestamp
    messages.append(current_time)
    messages_per_minute[user_id] = messages
    
    # Apply 1-second cooldown only if more than 5 messages in the last minute
    if len(messages) > MAX_MESSAGES_PER_MINUTE:
        if current_time - last_command_time.get(user_id, 0) < COMMAND_COOLDOWN:
            return True
    
    last_command_time[user_id] = current_time
    return False

def format_id(user_id):
    return f"U{user_id}"

RELEASE_ENTRY = re.compile(r"^##\s*\[(\d+\.\d+\.\d+)\]\s*-\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)
CHANGELOG_URL = "https://raw.githubusercontent.com/vaniok56/ORAR_UTM_FCIM_BOT/main/CHANGELOG.md"


def release_from_changelog(text):
    """Return the newest release entry from changelog text, or None."""
    match = RELEASE_ENTRY.search(text)
    if not match:
        return None
    version, released = match.groups()
    return version, datetime.datetime.strptime(released, "%Y-%m-%d").strftime("%d-%m-%Y")


def get_version():
    """Newest release from the local CHANGELOG.md, then from GitHub."""
    try:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(project_root, "CHANGELOG.md"), encoding="utf-8") as changelog:
            release = release_from_changelog(changelog.read())
        if release:
            return release
    except Exception as e:
        send_logs(f"Error reading version from CHANGELOG.md: {e}", 'error')

    try:
        response = requests.get(CHANGELOG_URL, timeout=5)
        if response.status_code == 200:
            release = release_from_changelog(response.text)
            if release:
                return release
    except Exception as e:
        send_logs(f"Error fetching CHANGELOG.md from GitHub: {e}", 'error')
    return "unknown", "unknown"

def extract_specs(groups):
    specs = {}
    spec_order = []  # To preserve original order
    for group in groups:
        spec = group[:-4]  # Extract specialty part (e.g., "TI" from "TI-241")
        if spec not in specs:
            specs[spec] = []
            spec_order.append(spec)
        specs[spec].append(group)
    return specs, spec_order # specs["TI"] = [TI-241, TI-242,...], spec_order = [TI, SI, FI,...]

def write_groups_to_json():
    # Check if we have groups loaded
    total_groups = 0
    for i in ["1", "2", "3", "4"]:
        if f"groups{i}" in globals():
            total_groups += len(globals()[f"groups{i}"])
            
    if total_groups == 0:
        send_logs("No groups loaded. Skipping overwrite of dynamic_group_lists.py to preserve existing data.", 'warning')
        return None, None, None

    years = {
        b"ye1": "  1  ",
        b"ye2": "  2  ",
        b"ye3": "  3  ",
        b"ye4": "  4  "
    }
    
    specialties = {}
    for year_num in ["1", "2", "3", "4"]:
        groups_var = globals()[f"groups{year_num}"]
        specs, spec_order = extract_specs(groups_var)
        
        specialties[year_num] = {}
        for spec in spec_order:  # Use ordered list
            key = f"{spec.lower()}{year_num}".encode()
            specialties[year_num][key] = f"  {spec}  "
    
    group_list = {}
    for year_num in ["1", "2", "3", "4"]:
        groups_var = globals()[f"groups{year_num}"]
        specs, spec_order = extract_specs(groups_var)
        
        group_list[year_num] = {}
        for spec in spec_order:  # Use ordered list
            spec_key = f"{spec}{year_num}"
            group_list[year_num][spec_key] = {}
            
            for group in groups_var:
                if not group.startswith(spec):
                    continue
                key = group.lower().replace('-', '').encode()
                group_list[year_num][spec_key][key] = f"  {group}  "
    
    # Write to a Python file
    current_dir = os.path.dirname(os.path.abspath(__file__))
    file_path = os.path.join(current_dir, "dynamic_group_lists.py")
    
    temp_path = f"{file_path}.tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            f.write("# This file was automatically generated\n\n")
            
            f.write("years = {\n")
            for k, v in years.items():
                f.write(f"        {k}: \"{v}\",\n")
            f.write("}\n\n")
            
            f.write("specialties = {\n")
            for year_num, year_specs in specialties.items():
                f.write(f"    \"{year_num}\":{{\n")
                for k, v in year_specs.items():
                    f.write(f"        {k}: \"{v}\",\n")
                f.write("    },\n\n")
            f.write("}\n\n")
            
            f.write("group_list = {\n")
            for year_num, year_groups in group_list.items():
                f.write(f"    \"{year_num}\":{{\n\n")
                for spec_key, spec_groups in year_groups.items():
                    f.write(f"        \"{spec_key}\": {{\n")
                    for k, v in spec_groups.items():
                        f.write(f"            b\"{k.decode()}\": \"{v}\",\n")
                    f.write("        },\n\n")
                f.write("    },\n\n")
            f.write("}\n")
        os.replace(temp_path, file_path)
        send_logs(f"Dynamic group lists have been written to {file_path}", 'info')
    except Exception as e:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        send_logs(f"Error writing dynamic_group_lists.py: {e}", 'error')
        return None, None, None
        
    return years, specialties, group_list

def load_schedule_file(file_path):
    wb = openpyxl.load_workbook(file_path, data_only=True)
    if not wb.sheetnames:
        raise ValueError(f"No sheets found in workbook {file_path}")

    schedule = wb[wb.sheetnames[0]]
    groups = extract_schedule_groups(schedule, schedule_column_start)
    if not groups:
        raise ValueError(f"No groups found in workbook {file_path}")
    if not all(isinstance(group, str) for group in groups):
        raise ValueError(f"Group headers must be text in workbook {file_path}")
    if not all(re.fullmatch(r"[A-Za-z]+-\d{3}", group) for group in groups):
        raise ValueError(f"Invalid group name in workbook {file_path}")
    group_keys = [group.lower().replace('-', '') for group in groups]
    if len(group_keys) != len(set(group_keys)):
        raise ValueError(f"Duplicate group name in workbook {file_path}")

    valid_days = set(week_days.values())
    valid_times = {slot[0] for slot in hours}
    day_starts = [
        row
        for row in range(1, min(schedule.max_row, 83) + 1)
        if schedule.cell(row=row, column=1).value in valid_days
    ]
    if not day_starts:
        raise ValueError(f"Missing weekday blocks in workbook {file_path}")

    for row_start in day_starts:
        block_times = {
            getMergedCellVal(schedule, schedule.cell(row=row, column=2))
            for row in range(row_start, row_start + 14)
        }
        if not valid_times.issubset(block_times):
            raise ValueError(f"Invalid course-time block in workbook {file_path}")

    return schedule, groups


def clear_schedule_caches():
    for cache in (day_row_start_cache, daily_schedule_cache, cell_value_cache,
                  next_course_cache, orele_cache,
                  schedule_groups_cache, daily_courses_cache, merged_cell_ranges):
        cache.clear()


def activate_schedule(schedule, groups, schedule_number):
    globals()[f"schedule{schedule_number}"] = schedule
    globals()[f"groups{schedule_number}"] = groups
    clear_schedule_caches()
    classifications_by_schedule.clear()
    for i in range(1, 5):
        classifications_by_schedule[id(globals()[f"schedule{i}"])] = load_classifications(f"schedules/orar{i}.xlsx")
