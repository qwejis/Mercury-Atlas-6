
import krpc
import time
import math
import traceback
import csv
import os
try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.worksheet.table import Table, TableStyleInfo
except ImportError:
    Workbook = None
    Font = PatternFill = Alignment = Border = Side = None
    Table = TableStyleInfo = None
import threading
from datetime import datetime


# ============================================================
# MERCURY ATLAS 6 - FRIENDSHIP 7
# Полная миссия: орбита -> 3 витка -> возвращение -> посадка
# ============================================================

TARGET_APOAPSIS = 80000
TARGET_PERIAPSIS = 70000

STAGE2_FUEL_LIMIT = 0.30
STAGE2_MIN_ALTITUDE = 20000

DEORBIT_PERIAPSIS = 30000
PARACHUTE_ALTITUDE = 5000

HEADING = 90

MAX_ASCENT_TIME = 900
MAX_CIRCULARIZATION_TIME = 1200
MAX_DEORBIT_TIME = 1800

DEORBIT_THROTTLE = 1.0
UPDATE_INTERVAL = 1.0

PARACHUTE_WAIT_TIMEOUT = 180


# ============================================================
# НАСТРОЙКА ФАЙЛОВ СТАТИСТИКИ
# ============================================================

timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

if "__file__" in globals():
    SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
else:
    SCRIPT_DIR = os.getcwd()

CSV_FILENAME = os.path.join(
    SCRIPT_DIR,
    "Mercury_Atlas6_Telemetry_" + timestamp + ".csv"
)

XLSX_FILENAME = os.path.join(
    SCRIPT_DIR,
    "Mercury_Atlas6_Telemetry_" + timestamp + ".xlsx"
)

TXT_FILENAME = os.path.join(
    SCRIPT_DIR,
    "Mercury_Atlas6_Report_" + timestamp + ".txt"
)

CSV_FIELDS = [
    "Дата и время",
    "Время игры, UT, с",
    "Время с начала миссии, с",
    "Этап миссии",
    "Событие",
    "Состояние корабля",
    "Текущая ступень",
    "Положение дросселя, %",
    "Высота над уровнем моря, м",
    "Высота над поверхностью, м",
    "Апогей, м",
    "Перигей, м",
    "Скорость относительно поверхности, м/с",
    "Орбитальная скорость, м/с",
    "Вертикальная скорость, м/с",
    "Горизонтальная скорость, м/с",
    "Ускорение по X, м/с²",
    "Ускорение по Y, м/с²",
    "Ускорение по Z, м/с²",
    "Перегрузка, G",
    "Широта",
    "Долгота",
    "Наклон, градусы",
    "Азимут, градусы",
    "Крен, градусы",
    "Угол атаки, градусы",
    "Давление, Па",
    "Плотность атмосферы, кг/м³",
    "Число Маха",
    "Скорость звука, м/с",
    "Масса корабля, кг",
    "Тяга, Н",
    "Максимальная тяга, Н",
    "Жидкое топливо, ед.",
    "Окислитель, ед.",
    "Монопропеллент, ед.",
    "Твёрдое топливо, ед.",
    "Ксенон, ед.",
    "Электричество, ед.",
    "Аблятор, ед.",
    "Топливо FL-TX900, %",
    "Топливо Oscar-B, %",
    "Большая полуось орбиты, м",
    "Эксцентриситет орбиты",
    "Наклонение орбиты, градусы",
    "Период орбиты, с",
    "Время до апогея, с",
    "Время до перигея, с",
    "Количество двигателей",
    "Количество парашютов",
    "Раскрытые парашюты"
]

csv_file = open(
    CSV_FILENAME,
    "w",
    newline="",
    encoding="utf-8-sig"
)

csv_writer = csv.DictWriter(
    csv_file,
    fieldnames=CSV_FIELDS,
    delimiter=";"
)

csv_writer.writeheader()
csv_file.flush()

csv_lock = threading.Lock()
telemetry_rows = []
telemetry_stop = threading.Event()
telemetry_thread = None

mission_start_wall = time.time()
mission_start_ut = None

current_phase = "Подготовка"
telemetry_samples = 0

flight_events = []

max_altitude_recorded = 0.0
max_speed_recorded = 0.0
max_g_recorded = 0.0

final_data = {}
mission_error = None


def safe_value(function, default=""):
    try:
        value = function()

        if value is None:
            return default

        if isinstance(value, float) and not math.isfinite(value):
            return default

        return value

    except Exception:
        return default


def safe_round(function, digits=2):
    value = safe_value(function, None)

    if value is None:
        return ""

    try:
        return round(float(value), digits)
    except Exception:
        return ""


def get_resource_amounts(target_vessel):
    totals = {
        "LiquidFuel": 0.0,
        "Oxidizer": 0.0,
        "MonoPropellant": 0.0,
        "SolidFuel": 0.0,
        "XenonGas": 0.0,
        "ElectricCharge": 0.0,
        "Ablator": 0.0
    }

    for part in target_vessel.parts.all:
        for resource in part.resources.all:
            if resource.name in totals:
                totals[resource.name] += resource.amount

    return totals


def get_tank_percentage(target_vessel, tank_name):
    current = 0.0
    maximum = 0.0

    for part in target_vessel.parts.all:
        if tank_name.lower() not in part.title.lower():
            continue

        for resource in part.resources.all:
            if resource.name in ("LiquidFuel", "Oxidizer"):
                current += resource.amount
                maximum += resource.max

    if maximum <= 0:
        return 0.0

    return current / maximum * 100.0


def collect_telemetry(
    target_sc,
    target_vessel,
    target_body,
    phase,
    event=""
):
    global telemetry_samples
    global max_altitude_recorded
    global max_speed_recorded
    global max_g_recorded

    flight_surface = target_vessel.flight(
        target_body.reference_frame
    )

    flight_inertial = target_vessel.flight(
        target_body.non_rotating_reference_frame
    )

    orbit = target_vessel.orbit

    velocity = safe_value(
        lambda: target_vessel.velocity(
            target_body.non_rotating_reference_frame
        ),
        (0.0, 0.0, 0.0)
    )

    acceleration = safe_value(
        lambda: flight_surface.acceleration,
        (0.0, 0.0, 0.0)
    )

    try:
        orbital_speed = math.sqrt(
            velocity[0] ** 2 +
            velocity[1] ** 2 +
            velocity[2] ** 2
        )
    except Exception:
        orbital_speed = ""

    try:
        acceleration_x = acceleration[0]
        acceleration_y = acceleration[1]
        acceleration_z = acceleration[2]
    except Exception:
        acceleration_x = ""
        acceleration_y = ""
        acceleration_z = ""

    altitude = safe_round(
        lambda: flight_surface.mean_altitude
    )

    surface_speed = safe_round(
        lambda: flight_surface.speed
    )

    vertical_speed = safe_round(
        lambda: flight_surface.vertical_speed
    )

    horizontal_speed = safe_round(
        lambda: flight_surface.horizontal_speed
    )

    g_force = safe_round(
        lambda: flight_surface.g_force
    )

    if altitude != "":
        max_altitude_recorded = max(
            max_altitude_recorded,
            altitude
        )

    if surface_speed != "":
        max_speed_recorded = max(
            max_speed_recorded,
            surface_speed
        )

    if g_force != "":
        max_g_recorded = max(
            max_g_recorded,
            g_force
        )

    resources = safe_value(
        lambda: get_resource_amounts(target_vessel),
        {}
    )

    if not resources:
        resources = {}

    engine_count = safe_value(
        lambda: len(target_vessel.parts.engines),
        ""
    )

    parachutes = safe_value(
        lambda: list(target_vessel.parts.parachutes),
        []
    )

    parachute_count = len(parachutes)

    deployed_count = sum(
        1 for chute in parachutes
        if safe_value(lambda: chute.deployed, False)
    )

    try:
        stage = target_vessel.control.current_stage
    except Exception:
        stage = ""

    try:
        situation = str(target_vessel.situation)
    except Exception:
        situation = ""

    try:
        throttle = target_vessel.control.throttle * 100
    except Exception:
        throttle = ""

    try:
        current_ut = target_sc.ut
    except Exception:
        current_ut = ""

    try:
        if current_ut != "" and mission_start_ut is not None:
            mission_elapsed = current_ut - mission_start_ut
        else:
            mission_elapsed = ""
    except Exception:
        mission_elapsed = ""

    row = {
        "Дата и время": datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S"
        ),
        "Время игры, UT, с": current_ut,
        "Время с начала миссии, с": mission_elapsed,
        "Этап миссии": phase,
        "Событие": event,
        "Состояние корабля": situation,
        "Текущая ступень": stage,
        "Положение дросселя, %": safe_round(
            lambda: throttle
        ),
        "Высота над уровнем моря, м": altitude,
        "Высота над поверхностью, м": safe_round(
            lambda: flight_surface.surface_altitude
        ),
        "Апогей, м": safe_round(
            lambda: orbit.apoapsis_altitude
        ),
        "Перигей, м": safe_round(
            lambda: orbit.periapsis_altitude
        ),
        "Скорость относительно поверхности, м/с": surface_speed,
        "Орбитальная скорость, м/с": safe_round(
            lambda: orbital_speed
        ),
        "Вертикальная скорость, м/с": vertical_speed,
        "Горизонтальная скорость, м/с": horizontal_speed,
        "Ускорение по X, м/с²": safe_round(
            lambda: acceleration_x
        ),
        "Ускорение по Y, м/с²": safe_round(
            lambda: acceleration_y
        ),
        "Ускорение по Z, м/с²": safe_round(
            lambda: acceleration_z
        ),
        "Перегрузка, G": g_force,
        "Широта": safe_round(
            lambda: flight_surface.latitude,
            6
        ),
        "Долгота": safe_round(
            lambda: flight_surface.longitude,
            6
        ),
        "Наклон, градусы": safe_round(
            lambda: flight_surface.pitch
        ),
        "Азимут, градусы": safe_round(
            lambda: flight_surface.heading
        ),
        "Крен, градусы": safe_round(
            lambda: flight_surface.roll
        ),
        "Угол атаки, градусы": safe_round(
            lambda: flight_surface.angle_of_attack
        ),
        "Давление, Па": safe_round(
            lambda: flight_surface.static_pressure
        ),
        "Плотность атмосферы, кг/м³": safe_round(
            lambda: flight_surface.atmospheric_density,
            6
        ),
        "Число Маха": safe_round(
            lambda: flight_surface.mach
        ),
        "Скорость звука, м/с": safe_round(
            lambda: flight_surface.speed_of_sound
        ),
        "Масса корабля, кг": safe_round(
            lambda: target_vessel.mass
        ),
        "Тяга, Н": safe_round(
            lambda: target_vessel.thrust
        ),
        "Максимальная тяга, Н": safe_round(
            lambda: target_vessel.max_thrust
        ),
        "Жидкое топливо, ед.": round(
            resources.get("LiquidFuel", 0.0), 3
        ),
        "Окислитель, ед.": round(
            resources.get("Oxidizer", 0.0), 3
        ),
        "Монопропеллент, ед.": round(
            resources.get("MonoPropellant", 0.0), 3
        ),
        "Твёрдое топливо, ед.": round(
            resources.get("SolidFuel", 0.0), 3
        ),
        "Ксенон, ед.": round(
            resources.get("XenonGas", 0.0), 3
        ),
        "Электричество, ед.": round(
            resources.get("ElectricCharge", 0.0), 3
        ),
        "Аблятор, ед.": round(
            resources.get("Ablator", 0.0), 3
        ),
        "Топливо FL-TX900, %": safe_round(
            lambda: get_tank_percentage(
                target_vessel, "FL-TX900"
            ), 2
        ),
        "Топливо Oscar-B, %": safe_round(
            lambda: get_tank_percentage(
                target_vessel, "Oscar-B"
            ), 2
        ),
        "Большая полуось орбиты, м": safe_round(
            lambda: orbit.semi_major_axis
        ),
        "Эксцентриситет орбиты": safe_round(
            lambda: orbit.eccentricity,
            6
        ),
        "Наклонение орбиты, градусы": safe_round(
            lambda: math.degrees(orbit.inclination)
        ),
        "Период орбиты, с": safe_round(
            lambda: orbit.period
        ),
        "Время до апогея, с": safe_round(
            lambda: orbit.time_to_apoapsis
        ),
        "Время до перигея, с": safe_round(
            lambda: orbit.time_to_periapsis
        ),
        "Количество двигателей": engine_count,
        "Количество парашютов": parachute_count,
        "Раскрытые парашюты": deployed_count
    }

    with csv_lock:
        csv_writer.writerow(row)
        csv_file.flush()
        telemetry_rows.append(row)

    telemetry_samples += 1

    return row


def record_event(name):
    event_time = time.time() - mission_start_wall

    flight_events.append({
        "name": name,
        "time": event_time
    })

    try:
        collect_telemetry(
            sc,
            vessel,
            body,
            current_phase,
            name
        )
    except Exception:
        pass


def telemetry_worker():
    """
    Отдельное подключение используется только для чтения
    параметров во время sc.warp_to().
    """

    worker_conn = None

    try:
        worker_conn = krpc.connect(
            name="Mercury Atlas 6 Telemetry Collector"
        )

        worker_sc = worker_conn.space_center
        worker_vessel = worker_sc.active_vessel
        worker_body = worker_vessel.orbit.body

        while not telemetry_stop.is_set():
            try:
                collect_telemetry(
                    worker_sc,
                    worker_vessel,
                    worker_body,
                    "Три витка"
                )
            except Exception:
                pass

            telemetry_stop.wait(1.0)

    except Exception:
        pass

    finally:
        if worker_conn is not None:
            try:
                worker_conn.close()
            except Exception:
                pass


def start_orbit_telemetry():
    global telemetry_thread

    telemetry_stop.clear()

    telemetry_thread = threading.Thread(
        target=telemetry_worker,
        daemon=True
    )

    telemetry_thread.start()


def stop_orbit_telemetry():
    telemetry_stop.set()

    if telemetry_thread is not None:
        telemetry_thread.join(timeout=5)


def write_report():
    """
    Создание понятного итогового отчёта на русском языке.
    """

    duration = time.time() - mission_start_wall

    def format_duration(seconds):
        seconds = max(0, int(seconds))

        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        remaining = seconds % 60

        if hours:
            return (
                str(hours) + " ч " +
                str(minutes) + " мин " +
                str(remaining) + " сек"
            )

        if minutes:
            return (
                str(minutes) + " мин " +
                str(remaining) + " сек"
            )

        return str(remaining) + " сек"

    def format_number(value, unit=""):
        if value is None or value == "":
            return "Нет данных"

        try:
            return f"{float(value):,.2f} {unit}".strip()
        except Exception:
            return str(value)

    with open(
        TXT_FILENAME,
        "w",
        encoding="utf-8"
    ) as report:

        report.write("=" * 65 + "\n")
        report.write("ОТЧЁТ О ПОЛЁТЕ MERCURY ATLAS 6\n")
        report.write("FRIENDSHIP 7\n")
        report.write("=" * 65 + "\n\n")

        report.write("1. ОБЩАЯ ИНФОРМАЦИЯ\n")
        report.write("-" * 65 + "\n")

        report.write(
            "Название корабля: " +
            str(final_data.get("name", "Не определено")) +
            "\n"
        )

        report.write(
            "Продолжительность работы программы: " +
            format_duration(duration) + "\n"
        )

        report.write(
            "Количество записей телеметрии: " +
            str(telemetry_samples) + "\n"
        )

        report.write(
            "Результат миссии: " +
            str(final_data.get("result", "Не определён")) +
            "\n"
        )

        report.write(
            "Состояние корабля: " +
            str(final_data.get("situation", "Нет данных")) +
            "\n\n"
        )

        report.write("2. ВЫСОТА И СКОРОСТЬ\n")
        report.write("-" * 65 + "\n")

        report.write(
            "Максимальная зарегистрированная высота: " +
            format_number(max_altitude_recorded, "м") +
            "\n"
        )

        report.write(
            "Максимальная зарегистрированная скорость " +
            "относительно поверхности: " +
            format_number(max_speed_recorded, "м/с") +
            "\n"
        )

        report.write(
            "Максимальная зарегистрированная перегрузка: " +
            format_number(max_g_recorded, "G") +
            "\n\n"
        )

        report.write("3. ПАРАМЕТРЫ ОРБИТЫ\n")
        report.write("-" * 65 + "\n")

        report.write(
            "Апогей: " +
            format_number(final_data.get("apoapsis"), "м") +
            "\n"
        )

        report.write(
            "Перигей: " +
            format_number(final_data.get("periapsis"), "м") +
            "\n"
        )

        report.write(
            "Период обращения: " +
            format_number(
                final_data.get("orbital_period"),
                "с"
            ) + "\n"
        )

        report.write(
            "Большая полуось: " +
            format_number(
                final_data.get("semi_major_axis"),
                "м"
            ) + "\n"
        )

        report.write(
            "Эксцентриситет: " +
            format_number(
                final_data.get("eccentricity")
            ) + "\n"
        )

        report.write(
            "Наклонение орбиты: " +
            format_number(
                final_data.get("inclination"),
                "град."
            ) + "\n\n"
        )

        report.write("4. ТОПЛИВО И РЕСУРСЫ\n")
        report.write("-" * 65 + "\n")

        for resource_name, resource_value in (
            final_data.get("resources", {}).items()
        ):
            report.write(
                resource_name + ": " +
                format_number(resource_value) + "\n"
            )

        report.write(
            "Остаток топлива FL-TX900: " +
            format_number(
                final_data.get("main_fuel"),
                "%"
            ) + "\n"
        )

        report.write(
            "Остаток топлива Oscar-B: " +
            format_number(
                final_data.get("oscar_fuel"),
                "%"
            ) + "\n\n"
        )

        report.write("5. ПОСАДКА\n")
        report.write("-" * 65 + "\n")

        report.write(
            "Высота в конце миссии: " +
            format_number(
                final_data.get("altitude"),
                "м"
            ) + "\n"
        )

        report.write(
            "Скорость в конце миссии: " +
            format_number(
                final_data.get("speed"),
                "м/с"
            ) + "\n"
        )

        report.write(
            "Количество парашютов: " +
            str(final_data.get("parachute_count", "Нет данных")) +
            "\n"
        )

        report.write(
            "Раскрыто парашютов: " +
            str(final_data.get("deployed_parachutes", "Нет данных")) +
            "\n\n"
        )

        report.write("6. СОБЫТИЯ МИССИИ\n")
        report.write("-" * 65 + "\n")

        if flight_events:
            for index, event in enumerate(flight_events, 1):
                report.write(
                    str(index) + ". " +
                    event["name"] +
                    " — " +
                    format_duration(event["time"]) +
                    " от начала программы\n"
                )
        else:
            report.write("События не зарегистрированы.\n")

        report.write("\n")
        report.write("=" * 65 + "\n")
        report.write("КОНЕЦ ОТЧЁТА\n")
        report.write("=" * 65 + "\n")



def write_excel_table():
    """
    Создаёт оформленную XLSX-таблицу из тех же строк, что записаны в CSV.
    Ширина каждого столбца рассчитывается по самому длинному значению.
    """
    if Workbook is None:
        raise RuntimeError(
            "Для XLSX требуется openpyxl. Установите: pip install openpyxl"
        )

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Телеметрия"

    # Заголовки
    sheet.append(CSV_FIELDS)

    # Снимок списка под блокировкой: поток телеметрии уже остановлен,
    # но блокировка оставлена для безопасного доступа.
    with csv_lock:
        rows_snapshot = list(telemetry_rows)

    for row in rows_snapshot:
        sheet.append([row.get(field, "") for field in CSV_FIELDS])

    # Закрепляем заголовок и включаем фильтрацию через таблицу Excel.
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False

    if sheet.max_row >= 2:
        table = Table(
            displayName="MercuryAtlas6Telemetry",
            ref=f"A1:{sheet.cell(row=sheet.max_row, column=sheet.max_column).coordinate}"
        )
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False
        )
        sheet.add_table(table)
    else:
        sheet.auto_filter.ref = sheet.dimensions

    header_fill = PatternFill("solid", fgColor="17365D")
    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    header_alignment = Alignment(
        horizontal="center",
        vertical="center",
        wrap_text=True
    )
    thin_gray = Side(style="hair", color="D9E2F3")

    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        cell.border = Border(bottom=Side(style="thin", color="FFFFFF"))

    sheet.row_dimensions[1].height = 34

    # Аккуратное выравнивание и форматирование данных.
    for row_cells in sheet.iter_rows(min_row=2):
        for cell in row_cells:
            cell.font = Font(name="Arial", size=10, color="202020")
            cell.alignment = Alignment(vertical="center")
            cell.border = Border(bottom=thin_gray)

    # Автоматическая ширина по самому длинному содержимому столбца.
    for column_cells in sheet.columns:
        column_letter = column_cells[0].column_letter
        max_length = 0

        for cell in column_cells:
            value = "" if cell.value is None else str(cell.value)
            max_length = max(max_length, len(value))

        sheet.column_dimensions[column_letter].width = max(10, max_length + 2)

    # Числовые форматы для удобного чтения в Excel.
    for row_idx in range(2, sheet.max_row + 1):
        for col_idx in range(1, sheet.max_column + 1):
            cell = sheet.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                cell.number_format = '#,##0.00'

    workbook.save(XLSX_FILENAME)


def update_final_data():
    global final_data

    if conn is None:
        return

    try:
        resources = get_resource_amounts(vessel)

        parachutes = list(vessel.parts.parachutes)

        final_data = {
            "name": vessel.name,
            "situation": str(vessel.situation),
            "apoapsis": vessel.orbit.apoapsis_altitude,
            "periapsis": vessel.orbit.periapsis_altitude,
            "orbital_period": vessel.orbit.period,
            "semi_major_axis": vessel.orbit.semi_major_axis,
            "eccentricity": vessel.orbit.eccentricity,
            "inclination": math.degrees(
                vessel.orbit.inclination
            ),
            "altitude": get_altitude(),
            "speed": vessel.flight(
                body.reference_frame
            ).speed,
            "main_fuel": get_main_fuel() * 100,
            "oscar_fuel": get_oscar_fuel() * 100,
            "resources": resources,
            "parachute_count": len(parachutes),
            "deployed_parachutes": sum(
                1 for chute in parachutes if chute.deployed
            )
        }

    except Exception:
        pass


# ============================================================
# ПОДКЛЮЧЕНИЕ
# ============================================================

print("=" * 60)
print("MERCURY ATLAS 6 - FRIENDSHIP 7")
print("AUTOPILOT INITIALIZATION")
print("=" * 60)

conn = None

try:
    conn = krpc.connect(name="Mercury Atlas 6 Autopilot")

    sc = conn.space_center
    vessel = sc.active_vessel
    body = vessel.orbit.body

    control = vessel.control
    autopilot = vessel.auto_pilot

    mission_start_ut = sc.ut

    print("Подключение успешно!")
    print("Корабль:", vessel.name)

    current_phase = "Подготовка"
    record_event("Подключение к кораблю")

    # ========================================================
    # ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
    # ========================================================

    def get_altitude():
        # Этот параметр остаётся для расчётов автопилота без изменений.
        return vessel.flight(body.reference_frame).mean_altitude

    def get_display_altitude():
        # Для вывода показываем высоту над местной поверхностью.
        return vessel.flight(body.reference_frame).surface_altitude

    def get_apoapsis():
        return vessel.orbit.apoapsis_altitude

    def get_periapsis():
        return vessel.orbit.periapsis_altitude

    def get_resource_totals(resource_name, tank_name=None):
        current = 0.0
        maximum = 0.0

        for part in vessel.parts.all:
            if tank_name is not None:
                if tank_name.lower() not in part.title.lower():
                    continue

            for resource in part.resources.all:
                if resource.name == resource_name:
                    current += resource.amount
                    maximum += resource.max

        return current, maximum

    def get_main_fuel():
        lf, lf_max = get_resource_totals(
            "LiquidFuel", "FL-TX900"
        )
        ox, ox_max = get_resource_totals(
            "Oxidizer", "FL-TX900"
        )

        if lf_max + ox_max <= 0:
            return 0.0

        return (lf + ox) / (lf_max + ox_max)

    def get_oscar_fuel():
        lf, lf_max = get_resource_totals(
            "LiquidFuel", "Oscar-B"
        )
        ox, ox_max = get_resource_totals(
            "Oxidizer", "Oscar-B"
        )

        if lf_max + ox_max <= 0:
            return 0.0

        return (lf + ox) / (lf_max + ox_max)

    def get_velocity():
        return vessel.velocity(body.non_rotating_reference_frame)

    def point_prograde():
        velocity = get_velocity()

        autopilot.reference_frame = (
            body.non_rotating_reference_frame
        )
        autopilot.target_direction = velocity
        autopilot.engaged = True
        autopilot.wait()

    def point_retrograde():
        velocity = get_velocity()

        retrograde = (
            -velocity[0],
            -velocity[1],
            -velocity[2]
        )

        autopilot.reference_frame = (
            body.non_rotating_reference_frame
        )
        autopilot.target_direction = retrograde
        autopilot.engaged = True
        autopilot.wait()

    def activate_stage():
        control.activate_next_stage()
        time.sleep(2)

    def stop_engine():
        control.throttle = 0.0

    def get_pitch(altitude):
        if altitude < 1000:
            return 90
        elif altitude < 5000:
            return 90 - ((altitude - 1000) * 10 / 4000)
        elif altitude < 10000:
            return 80 - ((altitude - 5000) * 20 / 5000)
        elif altitude < 20000:
            return 60 - ((altitude - 10000) * 35 / 10000)
        elif altitude < 30000:
            return 25 - ((altitude - 20000) * 20 / 10000)
        elif altitude < 40000:
            return 5 - ((altitude - 30000) * 5 / 10000)

        return 0

    def print_flight_info():
        print(
            "Высота:", round(get_display_altitude()),
            "| Апогей:", round(get_apoapsis()),
            "| Перигей:", round(get_periapsis()),
            "| Топливо:", round(get_main_fuel() * 100, 1), "%"
        )

    # ========================================================
    # 1. ВЫХОД НА ОРБИТУ
    # ========================================================

    current_phase = "Выход на орбиту"
    record_event("Начало выхода на орбиту")

    print("\nЭТАП 1: ВЫХОД НА ОРБИТУ")

    autopilot.reference_frame = (
        vessel.surface_reference_frame
    )
    autopilot.target_pitch_and_heading(90, HEADING)
    autopilot.engaged = True

    control.throttle = 1.0

    print("Запуск двигателей...")
    activate_stage()
    record_event("Запуск двигателей")

    ascent_start = time.time()
    stage2_activated = False

    while time.time() - ascent_start < MAX_ASCENT_TIME:

        altitude = get_altitude()
        apoapsis = get_apoapsis()
        fuel = get_main_fuel()

        pitch = get_pitch(altitude)

        autopilot.target_pitch_and_heading(
            pitch,
            HEADING
        )

        if (
            not stage2_activated
            and fuel <= STAGE2_FUEL_LIMIT
            and altitude >= STAGE2_MIN_ALTITUDE
            and control.current_stage == 3
        ):
            print("Отделение боковых ускорителей...")
            stop_engine()
            activate_stage()
            stage2_activated = True
            control.throttle = 1.0
            record_event("Отделение боковых ускорителей")

        if apoapsis >= TARGET_APOAPSIS:
            print("Целевой апогей достигнут.")
            stop_engine()
            record_event("Достигнут целевой апогей")
            break

        collect_telemetry(
            sc, vessel, body, current_phase
        )

        print_flight_info()
        time.sleep(UPDATE_INTERVAL)

    else:
        raise RuntimeError(
            "Не удалось достичь целевого апогея."
        )

    stop_engine()

    # ========================================================
    # 2. ОЖИДАНИЕ АПОГЕЯ
    # ========================================================

    current_phase = "Ожидание апогея"
    record_event("Начало ожидания апогея")

    print("\nЭТАП 2: ОЖИДАНИЕ АПОГЕЯ")

    while vessel.orbit.time_to_apoapsis > 3:
        collect_telemetry(
            sc, vessel, body, current_phase
        )
        time.sleep(1)

    print("Приближаемся к апогею.")
    record_event("Приближение к апогею")

    # ========================================================
    # 3. ЦИРКУЛЯРИЗАЦИЯ
    # ========================================================

    current_phase = "Циркуляризация"
    record_event("Начало циркуляризации")

    print("\nЭТАП 3: ЦИРКУЛЯРИЗАЦИЯ")

    point_prograde()
    control.throttle = 1.0

    circularization_start = time.time()

    while time.time() - circularization_start < MAX_CIRCULARIZATION_TIME:

        periapsis = get_periapsis()

        if periapsis >= TARGET_PERIAPSIS:
            break

        if periapsis >= 65000:
            control.throttle = 0.15
        elif periapsis >= 50000:
            control.throttle = 0.5
        else:
            control.throttle = 1.0

        collect_telemetry(
            sc, vessel, body, current_phase
        )

        print_flight_info()
        time.sleep(UPDATE_INTERVAL)

    stop_engine()
    autopilot.engaged = False

    if get_periapsis() < 0:
        raise RuntimeError(
            "Перигей отрицательный: устойчивая орбита не получена."
        )

    print("Орбита сформирована.")
    print("Апогей:", round(get_apoapsis()), "м")
    print("Перигей:", round(get_periapsis()), "м")

    record_event("Орбита сформирована")

    # ========================================================
    # 4. ОТДЕЛЕНИЕ ОСНОВНОЙ РАКЕТЫ
    # ========================================================

    current_phase = "Отделение основной ракеты"
    record_event("Подготовка к отделению основной ракеты")

    print("\nЭТАП 4: ОТДЕЛЕНИЕ ОСНОВНОЙ РАКЕТЫ")

    stop_engine()
    autopilot.engaged = False
    activate_stage()

    print("Основная ракета отделена.")
    print("Осталась капсула с двигателем LV-1.")

    record_event("Основная ракета отделена")

    # ========================================================
    # 5. ТРИ ВИТКА ВОКРУГ KERBIN
    # ========================================================

    current_phase = "Три витка"
    record_event("Начало орбитального ожидания")

    print("\nЭТАП 5: ТРИ ВИТКА")

    orbital_period = vessel.orbit.period
    start_ut = sc.ut
    target_ut = start_ut + orbital_period * 3

    print(
        "Период орбиты:",
        round(orbital_period / 60, 2),
        "минут"
    )

    print("Ожидание трёх витков...")

    # Сам вызов warp_to и его параметры не изменены.
    # Телеметрия во время ожидания собирается отдельным потоком.

    start_orbit_telemetry()

    try:
        sc.warp_to(target_ut)
    finally:
        stop_orbit_telemetry()

    record_event("Завершено ожидание трёх орбитальных периодов")

    print("Три витка завершены.")

    # ========================================================
    # 6. ТОРМОЖЕНИЕ ПЕРЕД ВХОДОМ В АТМОСФЕРУ
    # ========================================================

    current_phase = "Торможение"
    record_event("Начало торможения")

    print("\nЭТАП 6: ТОРМОЖЕНИЕ")

    point_retrograde()

    control.throttle = DEORBIT_THROTTLE

    deorbit_start = time.time()

    while time.time() - deorbit_start < MAX_DEORBIT_TIME:

        periapsis = get_periapsis()

        print(
            "Перигей:",
            round(periapsis),
            "м | Топливо Oscar-B:",
            round(get_oscar_fuel() * 100, 1),
            "%"
        )

        if periapsis <= DEORBIT_PERIAPSIS:
            print("Целевой перигей достигнут.")
            record_event("Достигнут целевой перигей")
            break

        collect_telemetry(
            sc, vessel, body, current_phase
        )

        time.sleep(UPDATE_INTERVAL)

    else:
        raise RuntimeError(
            "Не удалось выполнить торможение."
        )

    stop_engine()
    autopilot.engaged = False

    # ========================================================
    # 7. ВХОД В АТМОСФЕРУ
    # ========================================================

    current_phase = "Вход в атмосферу"
    record_event("Начало входа в атмосферу")

    print("\nЭТАП 7: ВХОД В АТМОСФЕРУ")

    stop_engine()
    autopilot.engaged = False

    while get_altitude() > PARACHUTE_ALTITUDE:
        collect_telemetry(
            sc, vessel, body, current_phase
        )

        print(
            "Высота:",
            round(get_display_altitude()),
            "м"
        )
        time.sleep(1)

    record_event("Достигнута высота раскрытия парашютов")

    # ========================================================
    # 8. РАСКРЫТИЕ ПАРАШЮТОВ
    # ========================================================

    current_phase = "Раскрытие парашютов"
    record_event("Начало раскрытия парашютов")

    print("\nЭТАП 8: РАСКРЫТИЕ ПАРАШЮТОВ")

    stop_engine()
    autopilot.engaged = False

    parachutes = list(vessel.parts.parachutes)

    if not parachutes:
        raise RuntimeError(
            "На активном корабле не найдены парашюты. "
            "Проверь, что активна именно капсула."
        )

    print("Найдено парашютов:", len(parachutes))

    parachute_start = time.time()

    while time.time() - parachute_start < PARACHUTE_WAIT_TIMEOUT:

        deployed_count = 0

        for chute in parachutes:

            if chute.deployed:
                deployed_count += 1
                continue

            if chute.safe_state == sc.ParachuteSafeState.safe:
                print("Парашют безопасен — раскрываем.")
                chute.deploy()
                time.sleep(1)

            else:
                print(
                    "Ожидание безопасного состояния парашюта:",
                    chute.safe_state
                )

        collect_telemetry(
            sc, vessel, body, current_phase
        )

        if deployed_count == len(parachutes):
            break

        time.sleep(1)

    if deployed_count != len(parachutes):
        print(
            "ВНИМАНИЕ: не все парашюты раскрыты. "
            "Проверь состояние парашютов в игре."
        )

    else:
        record_event("Все парашюты раскрыты")

    # ========================================================
    # 9. ОЖИДАНИЕ ПОСАДКИ
    # ========================================================

    current_phase = "Ожидание посадки"
    record_event("Начало ожидания посадки")

    print("\nЭТАП 9: ОЖИДАНИЕ ПОСАДКИ")

    stop_engine()
    autopilot.engaged = False

    while True:

        situation = vessel.situation

        collect_telemetry(
            sc, vessel, body, current_phase
        )

        if (
            situation == sc.VesselSituation.landed
            or situation == sc.VesselSituation.splashed
        ):
            break

        print(
            "Высота:",
            round(get_display_altitude()),
            "м | Скорость:",
            round(vessel.flight(body.reference_frame).speed, 1),
            "м/с"
        )

        time.sleep(2)

    record_event("Посадка завершена")

    print("\nПОСАДКА ЗАВЕРШЕНА!")
    print("Корабль:", vessel.name)
    print("Состояние:", vessel.situation)

    final_data["result"] = "Посадка завершена"

except Exception as error:

    mission_error = str(error)

    print("\nОШИБКА:", error)
    traceback.print_exc()

finally:

    stop_orbit_telemetry()

    if conn is not None:

        try:
            update_final_data()

            collect_telemetry(
                sc,
                vessel,
                body,
                current_phase,
                "Последняя запись"
            )

        except Exception:
            pass

        try:
            vessel.control.throttle = 0.0
            vessel.auto_pilot.engaged = False
        except Exception:
            pass

        conn.close()

    if mission_error is not None:
        final_data["result"] = "Миссия прервана: " + mission_error

    if "result" not in final_data:
        final_data["result"] = "Результат не определён"

    try:
        write_report()
    except Exception:
        pass

    try:
        csv_file.close()
    except Exception:
        pass

    try:
        write_excel_table()
    except Exception as excel_error:
        # Ошибка оформления таблицы не должна влиять на завершение миссии.
        try:
            with open(TXT_FILENAME, "a", encoding="utf-8") as report:
                report.write(
                    "\nНе удалось создать XLSX-таблицу: " +
                    str(excel_error) +
                    "\nПроверьте установку openpyxl: pip install openpyxl\n"
                )
        except Exception:
            pass

    print("\nАвтопилот завершил работу.")
