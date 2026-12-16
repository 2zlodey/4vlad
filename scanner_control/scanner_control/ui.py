from __future__ import annotations
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import time

import numpy as np
from PySide6 import QtCore as C, QtWidgets as W
import pyqtgraph as pg
import pyqtgraph.exporters
from . import protocol as p
from .transport import Server
from .dsp import samples, spectrum

STYLE = '''
QWidget { background: #191e23; color: #e0e7ec; font-size: 12px; }
QMainWindow, QScrollArea { background: #14181c; }
QGroupBox { border: 1px solid #495057; border-radius: 6px; margin-top: 14px; padding: 10px; font-weight: bold; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
QPushButton { background: #30373e; border: 1px solid #59636b; border-radius: 4px; padding: 6px 10px; }
QPushButton:hover { background: #3d4c57; border-color: #00c9ef; }
QPushButton:disabled { color: #65717b; background: #22272b; }
QPushButton[primary="true"] { background: #075c7c; border-color: #00c9ef; }
QPushButton[danger="true"] { border-color: #e66c65; color: #ffaaa4; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background: #222a30; border: 1px solid #4d5962; padding: 4px; border-radius: 3px; }
QTabBar::tab { background: #252c32; padding: 9px 12px; border: 1px solid #3d4850; }
QTabBar::tab:selected { background: #065d82; color: white; border-color: #00c9ef; }
QHeaderView::section { background: #303940; padding: 5px; border: 1px solid #49535c; }
QTableWidget { background: #171d22; gridline-color: #37434c; selection-background-color: #075470; }
QProgressBar { border: 1px solid #4d5962; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: #0781ab; }
QPlainTextEdit { background: #11171c; font-family: monospace; }
QLabel[warning="true"] { color: #ffcd4e; }
'''


def button(text, fn, primary=False, danger=False):
    b = W.QPushButton(text)
    b.setProperty('primary', primary)
    b.setProperty('danger', danger)
    def invoke():
        try:
            fn()
        except (ValueError, OSError, RuntimeError, queue.Full) as error:
            W.QMessageBox.warning(b.window(), 'Scanner Control', str(error))
    b.clicked.connect(invoke)
    return b


def number(value, low=0, high=7_000_000, decimals=3, step=1):
    s = W.QDoubleSpinBox()
    s.setDecimals(decimals)
    s.setRange(low, high)
    s.setSingleStep(step)
    s.setValue(value)
    s.setKeyboardTracking(False)
    return s


def integer(value, low=0, high=65535):
    s = W.QSpinBox()
    s.setRange(low, high)
    s.setValue(value)
    s.setKeyboardTracking(False)
    return s


def combo(values):
    c = W.QComboBox()
    c.addItems([str(x) for x in values])
    return c


def row(*widgets):
    w = W.QWidget()
    layout = W.QHBoxLayout(w)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in widgets:
        layout.addWidget(W.QLabel(item) if isinstance(item, str) else item)
    return w


def box(title):
    w = W.QGroupBox(title)
    layout = W.QVBoxLayout(w)
    return w, layout


def table(headers):
    t = W.QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch)
    t.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
    t.verticalHeader().hide()
    t.setMinimumHeight(120)
    return t


def append(t, values, limit=1500):
    if t.rowCount() >= limit:
        t.removeRow(0)
    i = t.rowCount()
    t.insertRow(i)
    for j, value in enumerate(values):
        t.setItem(i, j, W.QTableWidgetItem(str(value)))
    return i


def plot(xlabel, ylabel):
    w = pg.PlotWidget()
    w.setBackground('#11191f')
    w.showGrid(x=True, y=True, alpha=.2)
    w.setLabel('bottom', xlabel)
    w.setLabel('left', ylabel)
    w.setMinimumHeight(180)
    return w


class Window(W.QMainWindow):
    def __init__(self, demo=False, port=26531):
        super().__init__()
        self.setWindowTitle('Distributed Peleng · Scanner Control 0.1.0' + (' · DEMO' if demo else ''))
        self.resize(1450, 1020)
        self.server = None
        self.demo = demo
        self.demo_node = None
        self.nodes = {}
        self.peer = None
        self.active = 255
        self.frontends = []
        self.states = {}
        self.unsupported = set()
        self.pending = {}
        self.batch_busy = False
        self.batch_generation = 0
        self.stream_mode = None
        self.stream_generation = 0
        self.next_stream = 0
        self.recording = False
        self.record_index = 0
        self.record_base = None
        self.last_iq = None
        self.fft_axis = None
        self.max_hold = None
        self.waterfall = None
        self.iq_meta = None
        self.job = None
        self.det_poll = False
        self.det_candidates = []
        self.det_total = None
        self.det_offset = 0
        self.det_complete = False
        self.det_terminal = True
        self.next_poll = 0
        self.sweep_points = []
        self.sweep_values = []
        self.sweep_running = False
        self.sweep_generation = 0
        self.next_measure = 0
        self.repeat_measure = False
        self.history_t = []
        self.history_v = []
        self.started = time.monotonic()
        self.tx_count = self.rx_count = self.errors = 0
        self.last_answer = None
        self.wires = []
        self.build(port)
        self.timer = C.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30)
        if demo:
            C.QTimer.singleShot(0, self.start_server)

    def build(self, port):
        pg.setConfigOptions(antialias=False, imageAxisOrder='row-major')
        self.setStyleSheet(STYLE)
        central = W.QWidget()
        root = W.QVBoxLayout(central)
        self.setCentralWidget(central)
        self.bind = W.QLineEdit('127.0.0.1' if self.demo else '0.0.0.0')
        self.bind.setMaximumWidth(130)
        self.port = integer(port, 1, 65535)
        self.start_b = button('Запустить сервер', self.start_server, True)
        self.stop_b = button('Остановить', self.stop_server)
        self.stop_b.setEnabled(False)
        self.node_combo = W.QComboBox()
        self.node_combo.setMinimumWidth(240)
        self.node_combo.currentIndexChanged.connect(self.choose_node)
        self.connection = W.QLabel('Сервер остановлен')
        root.addWidget(row('Слушать IP', self.bind, 'UDP', self.port, self.start_b, self.stop_b,
                           self.connection, self.node_combo, button('VER', lambda: self.send(1, (), self.version_reply))))
        root.addWidget(W.QLabel('Узел подключается к IP этого компьютера. Приложение принимает UDP; адрес узла появится после рукопожатия.'))
        body = W.QHBoxLayout()
        root.addLayout(body, 1)
        sidebar = W.QWidget()
        sidebar.setMaximumWidth(285)
        left = W.QVBoxLayout(sidebar)
        left.setContentsMargins(0, 0, 0, 0)
        b, l = box('Приёмник')
        self.radios = W.QComboBox()
        self.channels = W.QComboBox()
        self.channels.addItem('RX1 · канал 0', 0)
        self.channels.currentIndexChanged.connect(self.channel_changed)
        l.addWidget(self.radios)
        l.addWidget(button('Обновить список SDR', self.inventory))
        l.addWidget(self.channels)
        l.addWidget(row(button('Выбрать', self.select_radio, True), button('Освободить', self.release_radio)))
        left.addWidget(b)
        b, l = box('Настройки RX')
        form = W.QFormLayout()
        self.freq = number(1000, 1, 7000, 3, 1)
        self.rate = number(2, .001, 100, 3, .1)
        self.bw = number(1.75, .001, 100, 3, .1)
        form.addRow('Частота, МГц', self.freq)
        form.addRow('Fs, MS/s', self.rate)
        form.addRow('Полоса, МГц', self.bw)
        l.addLayout(form)
        self.applied = W.QLabel('Факт: неизвестен')
        self.applied.setWordWrap(True)
        l.addWidget(self.applied)
        l.addWidget(row(button('Применить', self.apply_rx, True), button('Прочитать', self.read_rx)))
        self.bw_options = W.QLabel('Дискретные полосы: по дескриптору SDR')
        self.bw_options.setWordWrap(True)
        l.addWidget(self.bw_options)
        left.addWidget(b)
        b, l = box('Усиление')
        self.total_gain = W.QLabel('Общее усиление: неизвестно')
        l.addWidget(self.total_gain)
        self.lna = integer(0, 0, 255)
        self.vga = integer(30, 0, 255)
        self.lna_b = button('Установить LNA', lambda: self.set_stage(0x66, self.lna.value()))
        self.vga_b = button('Установить VGA', lambda: self.set_stage(0x67, self.vga.value()))
        l.addWidget(row(self.lna, self.lna_b))
        l.addWidget(row(self.vga, self.vga_b))
        l.addWidget(button('Прочитать усиление / поля', self.read_gain))
        self.gain_fields = W.QLabel('Поля 0x6E зависят от SDR; на bladeRF первое поле — общее усиление.')
        self.gain_fields.setWordWrap(True)
        l.addWidget(self.gain_fields)
        left.addWidget(b)
        b, l = box('Обслуживание')
        l.addWidget(button('Переоткрыть SDR', self.reinitialize))
        l.addWidget(button('Завершить процесс узла', self.exit_node, danger=True))
        left.addWidget(b)
        left.addStretch()
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(sidebar)
        scroll.setMaximumWidth(305)
        body.addWidget(scroll)
        self.tabs = W.QTabWidget()
        body.addWidget(self.tabs, 1)
        self.build_spectrum()
        self.build_measurements()
        self.build_detector()
        self.build_iq()
        self.build_commutator()
        self.build_node()
        self.log = W.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        self.log.setMaximumHeight(115)
        root.addWidget(row('Журнал', button('Сохранить лог', self.save_log), button('Очистить', self.log.clear)))
        root.addWidget(self.log)
        self.statusBar().showMessage('Готово. DEMO' if self.demo else 'Готово')

    def tab(self, title):
        w = W.QWidget()
        layout = W.QVBoxLayout(w)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(w)
        scroll.setFrameShape(W.QFrame.Shape.NoFrame)
        self.tabs.addTab(scroll, title)
        return layout

    def build_spectrum(self):
        l = self.tab('Спектр / водопад')
        self.fft_size = combo([256, 512, 1024, 2048, 4096])
        self.fft_size.setCurrentText('2048')
        self.spec_interval = integer(100, 30, 60000)
        self.hold = W.QCheckBox('Max hold')
        self.spec_state = W.QLabel('Остановлено')
        l.addWidget(row('FFT', self.fft_size, 'Интервал, мс', self.spec_interval,
                        button('Старт', lambda: self.start_stream('spectrum'), True),
                        button('Стоп', self.stop_stream), self.hold,
                        button('Сбросить', self.clear_spectrum)))
        l.addWidget(self.spec_state)
        l.addWidget(W.QLabel('FFT на ПК из отдельных IQ-блоков. Ось Y: мощность FFT-бина, dBFS; непрерывность блоков не гарантируется.'))
        self.spec_plot = plot('Частота, МГц', 'FFT-бин, dBFS')
        self.spec_curve = self.spec_plot.plot(pen=pg.mkPen('#00e5ff', width=1))
        self.hold_curve = self.spec_plot.plot(pen=pg.mkPen('#ffd55b', width=1))
        l.addWidget(self.spec_plot, 1)
        self.water_plot = plot('Частота, МГц', 'Возраст строки, блоки')
        self.water_image = pg.ImageItem(axisOrder='row-major')
        self.water_image.setLookupTable(pg.colormap.get('viridis').getLookupTable())
        self.water_plot.addItem(self.water_image)
        self.water_plot.invertY(True)
        l.addWidget(self.water_plot, 1)
        self.floor = number(-120, -180, 0, 0)
        self.ceiling = number(0, -120, 20, 0)
        l.addWidget(row('Шкала водопада, dBFS', self.floor, self.ceiling,
                        button('CSV', lambda: self.export_spectrum()),
                        button('PNG спектра', lambda: self.export_png(self.spec_plot)),
                        button('PNG водопада', lambda: self.export_png(self.water_plot))))

    def build_measurements(self):
        l = self.tab('Измерения')
        b, x = box('Одиночное измерение')
        self.measure_freq = number(1000, 1, 7000)
        self.measure_period = integer(250, 30, 60000)
        self.measure_value = W.QLabel('Нет результата')
        self.measure_value.setStyleSheet('font-size: 22px; color: #00e5ff')
        x.addWidget(row('МГц', self.measure_freq, button('Измерить', self.measure_once, True),
                        button('Измерить ADC', self.measure_adc),
                        'Период, мс', self.measure_period))
        x.addWidget(row(button('Старт серии', self.start_measure_series), button('Стоп серии', self.stop_measure_series)))
        x.addWidget(self.measure_value)
        l.addWidget(b)
        b, x = box('Диапазон')
        self.range_start = number(900, 1, 7000)
        self.range_stop = number(1100, 1, 7000)
        self.range_step = number(1, .001, 1000)
        x.addWidget(row('От, МГц', self.range_start, 'До', self.range_stop, 'Шаг', self.range_step))
        x.addWidget(row(button('Найти максимум (0x03)', self.range_max),
                        button('Пошаговый проход (0x02)', self.start_sweep, True),
                        button('Остановить проход', self.stop_sweep)))
        self.sweep_progress = W.QProgressBar()
        x.addWidget(self.sweep_progress)
        x.addWidget(W.QLabel('0x03 возвращает один максимум. Пошаговый проход — отдельные измерения 0x02; мощность относительная, с поправкой на RX gain.'))
        l.addWidget(b)
        plots = W.QSplitter()
        self.time_plot = plot('Время от запуска, с', 'Относительная мощность, dB')
        self.time_curve = self.time_plot.plot(pen='#00dcef')
        self.sweep_plot = plot('Частота, МГц', 'Относительная мощность, dB')
        self.sweep_curve = self.sweep_plot.plot(pen='#00dcef', symbol='o', symbolSize=3)
        plots.addWidget(self.time_plot)
        plots.addWidget(self.sweep_plot)
        l.addWidget(plots, 1)
        self.measure_table = table(['Время', 'Частота, МГц', 'Значение', 'Единицы'])
        l.addWidget(self.measure_table)
        l.addWidget(row(button('CSV измерений', lambda: self.export_table(self.measure_table)),
                        button('CSV прохода', self.export_sweep),
                        button('PNG прохода', lambda: self.export_png(self.sweep_plot))))

    def build_detector(self):
        l = self.tab('Детектор')
        b, x = box('Диапазон и CA-CFAR')
        self.det_start = number(800, 1, 7000)
        self.det_stop = number(6000, 1, 7000)
        self.antenna = W.QComboBox()
        self.antenna.addItem('0', 0)
        self.dwell = integer(100, 1, 60000)
        self.det_fft = combo([64, 128, 256, 512, 1024, 2048, 4096])
        self.det_fft.setCurrentText('2048')
        self.threshold = number(6, 0, 60, 2, .5)
        self.pfa = integer(1000, 1, 100000)
        self.training = integer(16, 1, 64)
        self.guard = integer(4, 0, 32)
        self.poll_period = integer(200, 50, 60000)
        x.addWidget(row('От, МГц', self.det_start, 'До', self.det_stop, 'Антенна ID', self.antenna))
        x.addWidget(row('Dwell, мс', self.dwell, 'FFT', self.det_fft, 'Порог, dB', self.threshold))
        x.addWidget(row('Pfa, ppm', self.pfa, 'Training / сторона', self.training, 'Guard / сторона', self.guard))
        x.addWidget(row('Опрос, мс', self.poll_period, button('Запустить задание', self.start_detector, True),
                        button('Получить / возобновить', self.resume_detector), button('Прекратить опрос', self.stop_detector_poll)))
        x.addWidget(W.QLabel('Прекращение опроса не отменяет задание на узле. Физическое переключение антенны прошивкой пока не выполняется.'))
        l.addWidget(b)
        self.det_progress = W.QProgressBar()
        self.det_progress.setRange(0, 1000)
        self.det_label = W.QLabel('Нет задания')
        l.addWidget(self.det_label)
        l.addWidget(self.det_progress)
        self.det_plot = plot('Центр, МГц', 'Мощность кандидата, dBFS')
        self.det_dots = self.det_plot.plot(pen=None, symbol='o', symbolBrush='#00e5ff', symbolSize=7)
        self.det_widths = pg.ErrorBarItem()
        self.det_plot.addItem(self.det_widths)
        l.addWidget(self.det_plot, 1)
        self.snr_filter = number(0, 0, 327, 2)
        self.snr_filter.valueChanged.connect(self.render_candidates)
        l.addWidget(row('Мин. SNR, dB', self.snr_filter,
                        button('Настроиться на выбранный', self.tune_candidate),
                        button('CSV', self.export_detector), button('PNG', lambda: self.export_png(self.det_plot))))
        self.det_table = table(['Центр, МГц', 'Полоса, кГц', 'Мощность, dBFS', 'SNR, dB'])
        l.addWidget(self.det_table)

    def build_iq(self):
        l = self.tab('IQ / запись')
        self.iq_pairs = integer(4096, 1, 4096)
        self.iq_interval = integer(100, 30, 60000)
        l.addWidget(row('IQ-пар', self.iq_pairs, 'Интервал, мс', self.iq_interval,
                        button('Получить блок', self.get_iq, True),
                        button('Старт серии', lambda: self.start_stream('iq')), button('Стоп серии', self.stop_stream)))
        self.iq_label = W.QLabel('Нет IQ-блока')
        l.addWidget(self.iq_label)
        self.iq_tabs = W.QTabWidget()
        self.iq_time = plot('Индекс отсчёта в блоке', 'Нормированная амплитуда')
        self.i_curve = self.iq_time.plot(pen='#00e5ff', name='I')
        self.q_curve = self.iq_time.plot(pen='#d875ff', name='Q')
        self.iq_time.addLegend()
        self.constellation = plot('I', 'Q')
        self.constellation.setAspectLocked(True)
        self.const_points = self.constellation.plot(pen=None, symbol='o', symbolSize=3, symbolBrush='#00d5e7')
        self.iq_spec = plot('Частота, МГц', 'FFT-бин, dBFS')
        self.iq_spec_curve = self.iq_spec.plot(pen='#00e5ff')
        self.iq_tabs.addTab(self.iq_time, 'I / Q во времени')
        self.iq_tabs.addTab(self.constellation, 'Созвездие')
        self.iq_tabs.addTab(self.iq_spec, 'Спектр')
        l.addWidget(self.iq_tabs, 1)
        b, x = box('Сохранение на этом ПК')
        self.iq_path = W.QLineEdit(str(Path.home() / 'captures' / 'rx.iq'))
        x.addWidget(row(self.iq_path, button('Выбрать…', self.browse_iq)))
        x.addWidget(row(button('Сохранить последний блок', self.save_iq),
                        button('Начать запись серии', self.start_recording), button('Остановить запись', self.stop_recording)))
        x.addWidget(W.QLabel('Каждый блок сохраняется отдельно: raw interleaved IQ + JSON с метаданными. Пропуски между блоками возможны.'))
        l.addWidget(b)
        b, x = box('Запись на узле')
        x.addWidget(button('Сохранить блок на узле (0x71)', self.save_node_iq))
        x.addWidget(W.QLabel('Требуется --iq-file при запуске узла. Удалённый путь текущим протоколом не выбирается.'))
        l.addWidget(b)
        self.record_table = table(['Время', 'Пар', 'Формат', 'Байт', 'Назначение / результат'])
        l.addWidget(self.record_table)

    def build_commutator(self):
        l = self.tab('Коммутатор')
        warn = W.QLabel('Не поддерживается текущей прошивкой узла: аппаратные обработчики 0xC8 / 0xC9 — заглушки.')
        warn.setWordWrap(True)
        warn.setProperty('warning', True)
        l.addWidget(warn)
        self.board_channel = integer(0, 0, 1)
        self.board_antenna = integer(0, 0, 255)
        self.board_path = integer(0, 0, 255)
        b, x = box('Внешняя плата')
        x.addWidget(row('Канал платы', self.board_channel, 'Антенна', self.board_antenna,
                        'Значение RF-тракта', self.board_path))
        x.addWidget(W.QLabel('Канал внешней платы не является ID SDR. Единицы значения RF-тракта пока не определены.'))
        disabled = button('Применить', lambda: None)
        disabled.setEnabled(False)
        x.addWidget(disabled)
        x.addWidget(button('Проверить ответы UNSUPPORTED', self.check_commutator))
        l.addWidget(b)
        self.comm_table = table(['Команда', 'Ответ', 'Аппаратное действие'])
        l.addWidget(self.comm_table)
        l.addStretch()

    def build_node(self):
        l = self.tab('Узел / журнал')
        self.node_info = W.QPlainTextEdit()
        self.node_info.setReadOnly(True)
        self.node_info.setMaximumHeight(190)
        l.addWidget(self.node_info)
        self.timeout = integer(2000, 100, 600000)
        self.pause = integer(0, 0, 60000)
        self.hex = W.QCheckBox('HEX выбранного пакета')
        self.hex.toggled.connect(self.show_packet)
        l.addWidget(row('Таймаут команды, мс', self.timeout, 'Пауза между командами, мс', self.pause,
                        button('Обновить VER / SDR', self.refresh_node)))
        l.addWidget(W.QLabel('Автоматических повторов команд нет. При таймауте состояние неизвестно. Для 0x03 может потребоваться больший таймаут.'))
        self.cap_text = W.QPlainTextEdit()
        self.cap_text.setReadOnly(True)
        self.cap_text.setMaximumHeight(190)
        l.addWidget(self.cap_text)
        self.wire_table = table(['Время', 'TX/RX', 'Узел', 'Request ID', 'Команда', 'Байт'])
        self.wire_table.itemSelectionChanged.connect(self.show_packet)
        l.addWidget(self.wire_table, 1)
        l.addWidget(row(self.hex, button('Экспорт журнала', lambda: self.export_table(self.wire_table)),
                        button('Очистить журнал пакетов', self.clear_wire)))
        self.packet = W.QPlainTextEdit()
        self.packet.setReadOnly(True)
        self.packet.setMaximumHeight(110)
        l.addWidget(self.packet)

    def note(self, message):
        self.log.appendPlainText(datetime.now().strftime('%H:%M:%S.%f')[:-3] + '  ' + message)

    def channel(self):
        return self.channels.currentData() or 0

    def state_key(self):
        return (self.peer, self.active, self.channel())

    def state(self):
        return self.states.setdefault(self.state_key(), {})

    def descriptor(self):
        return next((r for r in self.frontends if r['id'] == self.active), None)

    def require_rx(self):
        if not self.peer or self.active == 255:
            raise ValueError('Сначала подключите узел и выберите SDR.')

    def ensure_idle(self, allow_job=False):
        if self.pending or self.batch_busy or self.stream_mode or self.sweep_running or self.repeat_measure or self.det_poll:
            raise ValueError('Сначала остановите текущую серию / опрос и дождитесь ответа команды.')
        if not allow_job and self.job and not self.det_terminal:
            raise ValueError('Задание детектора ещё не завершено. Возобновите опрос; остановка опроса не отменяет задание.')

    def start_server(self):
        if self.server:
            return
        self.server = Server(self.bind.text().strip(), self.port.value())
        self.server.start()
        self.start_b.setEnabled(False)
        self.bind.setEnabled(False)
        self.port.setEnabled(False)
        self.stop_b.setEnabled(True)
        self.connection.setText('Запуск…')

    def stop_server(self):
        self.stop_automation()
        if self.demo_node:
            self.demo_node.stop()
            self.demo_node = None
        if self.server:
            self.server.stop()
            self.server = None
        self.pending.clear()
        self.peer = None
        self.active = 255
        self.frontends = []
        self.states.clear()
        self.unsupported.clear()
        self.nodes.clear()
        self.last_iq = None
        self.job = None
        self.det_terminal = True
        self.det_complete = False
        self.node_combo.clear()
        self.radios.clear()
        self.clear_spectrum()
        self.render_applied()
        self.connection.setText('Сервер остановлен')
        self.start_b.setEnabled(True)
        self.bind.setEnabled(True)
        self.port.setEnabled(True)
        self.stop_b.setEnabled(False)

    def send(self, op, args=(), callback=None, *, checked=True):
        if not self.server or not self.peer:
            raise ValueError('Узел не подключён. Сначала запустите сервер и направьте узел на IP этого ПК.')
        if len(self.pending) >= 32:
            raise ValueError('Очередь команд заполнена')
        token = self.server.submit(self.peer, op, args, self.timeout.value() / 1000)
        self.pending[token] = (callback, op, tuple(args), self.peer, self.state_key(), checked)
        return token

    def batch(self, commands):
        # Reserve the sequence even between replies and scheduled sends.
        if not commands:
            return
        if self.batch_busy:
            raise ValueError('Дождитесь завершения последовательности команд')
        self.batch_busy = True
        self.batch_generation += 1
        generation = self.batch_generation
        peer = self.peer
        def step(index):
            if generation != self.batch_generation or not self.server or self.peer != peer:
                return
            op, args, callback = commands[index]
            def done(result):
                last = index == len(commands) - 1
                if last:
                    self.batch_busy = False
                if callback:
                    callback(result)
                if not last and generation == self.batch_generation:
                    C.QTimer.singleShot(self.pause.value(), lambda: step(index + 1))
            self.send(op, args, done)
        step(0)

    def choose_node(self, index):
        if index < 0:
            return
        target = self.node_combo.itemData(index)
        if target == self.peer:
            return
        if self.pending or self.batch_busy:
            old = self.node_combo.findData(self.peer)
            self.node_combo.blockSignals(True)
            self.node_combo.setCurrentIndex(old)
            self.node_combo.blockSignals(False)
            self.note('Смена узла отложена: дождитесь ответа текущей команды.')
            return
        self.stop_automation()
        self.peer = target
        self.active = 255
        self.frontends = []
        self.radios.clear()
        self.job = None
        self.det_terminal = True
        self.det_complete = False
        self.last_iq = None
        self.last_answer = None
        self.clear_spectrum()
        node = self.nodes[target]
        self.antenna.clear()
        for a in node['antennas']:
            if self.antenna.findData(a['input']) < 0 and 0 <= a['input'] <= 255:
                self.antenna.addItem(str(a['input']), a['input'])
        if self.antenna.count() == 0:
            self.antenna.addItem('0', 0)
        self.show_node()
        self.refresh_node()

    def show_node(self):
        if self.peer:
            node = self.nodes[self.peer]
            self.node_info.setPlainText(json.dumps(dict(peer=self.peer, **node), indent=2, ensure_ascii=False))

    def version_reply(self, result):
        self.nodes[self.peer]['software_version'] = result['version']
        self.show_node()

    def refresh_node(self):
        self.ensure_idle(allow_job=True)
        self.batch([(1, (), self.version_reply), (4, (), self.inventory_reply)])

    def inventory(self):
        self.ensure_idle(allow_job=True)
        self.send(4, (), self.inventory_reply)

    def inventory_reply(self, result):
        self.frontends = result['frontends']
        self.active = result['active_id']
        self.radios.clear()
        for radio in self.frontends:
            # The wire descriptor contains no name/model string.
            self.radios.addItem(f"SDR ID {radio['id']} · RX {radio['rx_channels']} / TX {radio['tx_channels']} · {radio['sample_resolution_bits']} bit", radio['id'])
        if self.active != 255:
            self.radios.setCurrentIndex(self.radios.findData(self.active))
        self.cap_text.setPlainText(json.dumps(result, indent=2))
        self.update_capabilities()
        if self.demo and self.active == 255 and self.frontends:
            self.select_radio(auto_configure=True)

    def select_radio(self, auto_configure=False):
        self.ensure_idle()
        rid = self.radios.currentData()
        if rid is None:
            raise ValueError('В списке нет SDR')
        def done(r):
            changed = self.active != r['active_id']
            self.active = r['active_id']
            if changed:
                self.invalidate_rx()
            self.update_capabilities()
            if auto_configure:
                self.apply_rx()
        self.send(5, (rid,), done)

    def release_radio(self):
        self.ensure_idle()
        def done(r):
            self.active = r['active_id']
            self.invalidate_rx()
            self.update_capabilities()
        self.send(5, (255,), done)

    def update_capabilities(self):
        d = self.descriptor()
        ch = self.channel()
        self.channels.blockSignals(True)
        self.channels.clear()
        for i in range(d['rx_channels'] if d else 1):
            self.channels.addItem(f'RX{i + 1} · канал {i}', i)
        self.channels.setCurrentIndex(min(ch, self.channels.count() - 1))
        self.channels.blockSignals(False)
        self._stable_channel = self.channels.currentIndex()
        if d:
            for field, widget in [('frequency', self.freq), ('sample_rate', self.rate), ('bandwidth', self.bw)]:
                widget.setRange(d[field + '_min_hz'] / 1e6, d[field + '_max_hz'] / 1e6)
                widget.setSingleStep(max(.001, d[field + '_step_hz'] / 1e6))
            opts = d['bandwidth_options']
            self.bw_options.setText('Дискретные полосы, МГц: ' + ', '.join(f'{v/1e6:g}' for v in opts) if opts else 'Полоса: диапазон/шаг из дескриптора; факт — из ACK установки.')
        self.render_applied()

    def channel_changed(self):
        if self.pending or self.batch_busy or self.stream_mode or self.sweep_running or self.det_poll or self.repeat_measure:
            self.channels.blockSignals(True)
            # Keep command context stable until all in-flight work is complete.
            self.channels.setCurrentIndex(getattr(self, '_stable_channel', 0))
            self.channels.blockSignals(False)
            self.note('Остановите операции перед сменой RX-канала.')
            return
        self._stable_channel = self.channels.currentIndex()
        self.last_iq = None
        self.clear_spectrum()
        self.render_applied()

    def invalidate_rx(self):
        for key in list(self.states):
            if key[0] == self.peer:
                del self.states[key]
        self.last_iq = None
        self.clear_spectrum()
        self.render_applied()

    def render_applied(self):
        s = self.state()
        self.applied.setText('Факт, МГц / MS/s / МГц: ' + ' / '.join(f'{s[k]/1000:.3f}' if k in s else '—' for k in ('freq', 'rate', 'bw')))
        self.total_gain.setText(f"Общее усиление: {s['gain']:.2f} dB" if 'gain' in s else 'Общее усиление: неизвестно')
        self.lna_b.setEnabled((self.peer, self.active, 0x66) not in self.unsupported and self.active != 255)
        self.vga_b.setEnabled((self.peer, self.active, 0x67) not in self.unsupported and self.active != 255)

    def setting_reply(self, key):
        state_key = self.state_key()
        def done(r):
            self.states.setdefault(state_key, {})[key] = r['value']
            if key in ('freq', 'rate'):
                self.clear_spectrum()
            self.render_applied()
        return done

    def apply_rx(self):
        self.require_rx()
        self.ensure_idle()
        d = self.descriptor()
        values = [('frequency', self.freq, 'freq', 0x64), ('sample_rate', self.rate, 'rate', 0x65), ('bandwidth', self.bw, 'bw', 0x68)]
        commands = []
        for field, widget, key, op in values:
            khz = round(widget.value() * 1000)
            hz = khz * 1000
            if d:
                lo, hi, step = (d[field + suffix] for suffix in ('_min_hz', '_max_hz', '_step_hz'))
                if not lo <= hz <= hi or (step and (hz - lo) % step):
                    raise ValueError(f'{field}: значение вне диапазона / шага SDR')
                if field == 'bandwidth' and d['bandwidth_options'] and hz not in d['bandwidth_options']:
                    raise ValueError('Выберите дискретную полосу из списка под настройками RX')
            commands.append((op, (self.channel(), khz), self.setting_reply(key)))
        self.batch(commands)

    def read_rx(self):
        self.require_rx()
        self.ensure_idle()
        ch = self.channel()
        self.batch([(0x6a, (ch,), self.setting_reply('freq')),
                    (0x6c, (ch,), self.setting_reply('rate')),
                    (0x6b, (ch,), self.setting_reply('gain'))])

    def set_stage(self, op, value):
        self.require_rx()
        self.ensure_idle()
        self.batch([(op, (self.channel(), value), None),
                    (0x6b, (self.channel(),), self.setting_reply('gain'))])

    def read_gain(self):
        self.require_rx()
        self.ensure_idle()
        def fields(r):
            self.gain_fields.setText(f"Поля 0x6E: {r['lna']} / {r['vga']} dB. Их смысл зависит от SDR; это не гарантированно отдельные LNA/VGA.")
        self.batch([(0x6b, (self.channel(),), self.setting_reply('gain')), (0x6e, (self.channel(),), fields)])

    def reinitialize(self):
        self.require_rx()
        self.ensure_idle()
        self.send(0x69, (), lambda r: self.invalidate_rx())

    def exit_node(self):
        self.ensure_idle(allow_job=True)
        answer = W.QMessageBox.question(self, 'Завершить узел', 'Завершить удалённый процесс scanner_node? Для нового подключения потребуется его запуск.')
        if answer == W.QMessageBox.StandardButton.Yes:
            self.send(0xde, (), lambda r: self.node_exited())

    def node_exited(self):
        self.active = 255
        self.invalidate_rx()
        self.last_answer = None
        self.connection.setText('Узел завершён')
        self.note('EXIT подтверждён. Для повторного подключения запустите scanner_node.')

    def require_iq(self):
        self.require_rx()
        s = self.state()
        if 'freq' not in s or 'rate' not in s:
            raise ValueError('Для IQ сначала примените или прочитайте частоту и sample rate. Полоса должна быть настроена на узле.')

    def clear_spectrum(self):
        self.max_hold = self.waterfall = self.fft_axis = None
        if hasattr(self, 'spec_curve'):
            self.spec_curve.clear()
            self.hold_curve.clear()
            self.water_image.clear()

    def start_stream(self, mode):
        self.ensure_idle()
        self.require_iq()
        self.stream_mode = mode
        self.stream_generation += 1
        self.next_stream = 0
        self.spec_state.setText('Получение IQ…')

    def stop_stream(self):
        self.stream_mode = None
        self.stream_generation += 1
        self.stop_recording()
        self.spec_state.setText('Остановлено')

    def get_iq(self):
        self.ensure_idle()
        self.require_iq()
        self.request_iq()

    def request_iq(self):
        mode = self.stream_mode
        count = max(int(self.fft_size.currentText()), 2) if mode == 'spectrum' else self.iq_pairs.value()
        d = self.descriptor()
        state = self.state().copy()
        metadata = dict(node_id=self.nodes[self.peer]['node_id'], peer=list(self.peer), frontend_id=self.active,
                        channel=self.channel(), frequency_hz=state['freq'] * 1000, sample_rate_hz=state['rate'] * 1000,
                        bandwidth_hz=state.get('bw', 0) * 1000, gain_db=state.get('gain'),
                        resolution_bits=d['sample_resolution_bits'] if d else 16,
                        timestamp_utc=datetime.now(timezone.utc).isoformat(),
                        continuity='independent_block')
        self.send(0x70, (self.channel(), count), lambda r: self.iq_reply(r, metadata))

    def iq_reply(self, r, meta):
        meta.update(format=r['format'], pairs=r['pairs'])
        if r['format'] == 2 and meta['resolution_bits'] == 12:
            meta['encoding'] = 'SC16_Q11_LE'
        else:
            meta['encoding'] = 'SC8' if r['format'] == 1 else f"SC16_LE_{meta['resolution_bits']}bit"
        self.last_iq = r['iq']
        self.iq_meta = meta
        iq = samples(r['iq'], r['format'], meta['resolution_bits'])
        self.i_curve.setData(iq.real)
        self.q_curve.setData(iq.imag)
        self.const_points.setData(iq.real, iq.imag)
        if len(iq) >= 3:
            self.render_spectrum(iq, meta)
        else:
            self.clear_spectrum()
            self.iq_spec_curve.clear()
        self.iq_label.setText(f"{r['pairs']} пар · {len(r['iq'])} байт · {meta['encoding']} · RX {r['channel']} · {meta['frequency_hz']/1e6:.3f} МГц")
        self.spec_state.setText('IQ получен · ' + datetime.now().strftime('%H:%M:%S'))
        if self.recording:
            self.record_index += 1
            self.write_iq(self.record_base.with_name(f'{self.record_base.stem}_{self.record_index:06d}.iq'))
        interval = self.spec_interval.value() if self.stream_mode == 'spectrum' else self.iq_interval.value()
        self.next_stream = time.monotonic() + max(interval, self.pause.value()) / 1000

    def render_spectrum(self, iq, meta):
        axis, db = spectrum(iq, meta['sample_rate_hz'], meta['frequency_hz'], int(self.fft_size.currentText()))
        self.iq_spec_curve.setData(axis, db)
        self.spec_curve.setData(axis, db)
        if self.fft_axis is None or len(axis) != len(self.fft_axis) or not np.array_equal(axis, self.fft_axis):
            self.max_hold = db.copy()
            self.waterfall = np.full((180, len(db)), self.floor.value(), dtype=np.float32)
        else:
            self.max_hold = np.maximum(self.max_hold, db)
        self.fft_axis = axis
        self.last_fft = db
        self.hold_curve.setData(axis, self.max_hold if self.hold.isChecked() else np.full(len(db), np.nan))
        self.waterfall[1:] = self.waterfall[:-1]
        self.waterfall[0] = db
        low, high = self.floor.value(), self.ceiling.value()
        if low >= high:
            high = low + 1
        self.water_image.setImage(self.waterfall, autoLevels=False, levels=(low, high))
        spacing = meta['sample_rate_hz'] / len(db) / 1e6
        self.water_image.setRect(C.QRectF(axis[0] - spacing / 2, 0, spacing * len(db), 180))

    def browse_iq(self):
        path, _ = W.QFileDialog.getSaveFileName(self, 'Путь IQ на этом компьютере', self.iq_path.text(), 'IQ (*.iq)')
        if path:
            self.iq_path.setText(path)

    def write_iq(self, path):
        if self.last_iq is None:
            raise ValueError('Сначала получите IQ-блок')
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        sidecar = Path(str(path) + '.json')
        if path.exists() or sidecar.exists():
            raise ValueError(f'Файл уже существует: {path}. Выберите другой путь.')
        # Exclusive creation protects previous recordings from accidental overwrites.
        with path.open('xb') as f:
            f.write(self.last_iq)
        try:
            with sidecar.open('x', encoding='utf-8') as f:
                json.dump(self.iq_meta, f, indent=2, ensure_ascii=False)
        except Exception:
            path.unlink()
            raise
        append(self.record_table, [datetime.now().strftime('%H:%M:%S'), self.iq_meta['pairs'],
                                  self.iq_meta['encoding'], len(self.last_iq), str(path)])
        self.note(f'IQ сохранён: {path}')

    def save_iq(self):
        if not self.iq_path.text().strip():
            raise ValueError('Выберите путь сохранения IQ')
        self.write_iq(self.iq_path.text())

    def start_recording(self):
        if self.stream_mode or self.pending:
            raise ValueError('Остановите серию перед запуском записи')
        if not self.iq_path.text().strip():
            raise ValueError('Выберите путь сохранения IQ')
        self.start_stream('iq')
        self.record_base = Path(self.iq_path.text()).expanduser()
        self.record_index = 0
        self.recording = True
        self.note('Запись отдельных блоков IQ на ПК начата')

    def stop_recording(self):
        if self.recording:
            self.note(f'Запись остановлена; сохранено блоков: {self.record_index}')
        self.recording = False

    def save_node_iq(self):
        self.require_rx()
        self.ensure_idle()
        def done(r):
            append(self.record_table, [datetime.now().strftime('%H:%M:%S'), r['pairs'], r['format'], r['bytes'], 'Узел: запись подтверждена'])
            self.note('0x71: узел подтвердил запись IQ; путь задаётся его --iq-file')
        self.send(0x71, (self.channel(), self.iq_pairs.value()), done)

    def measure_once(self):
        self.require_rx()
        self.ensure_idle()
        self.send_measure()

    def send_measure(self):
        khz = round(self.measure_freq.value() * 1000)
        self.send(2, (self.channel(), khz), lambda r: self.measure_reply(r, khz))

    def measure_reply(self, r, khz):
        # 0x02 retunes RX; confirmed measurement establishes frequency, not Fs/BW.
        self.state()['freq'] = khz
        self.clear_spectrum()
        self.render_applied()
        self.measure_value.setText(f"{r['power']:.2f} dB · относительная мощность")
        append(self.measure_table, [datetime.now().strftime('%H:%M:%S'), f'{khz/1000:.3f}', f"{r['power']:.2f}", 'dB, с поправкой на RX gain'])
        self.history_t.append(time.monotonic() - self.started)
        self.history_v.append(r['power'])
        self.history_t = self.history_t[-2000:]
        self.history_v = self.history_v[-2000:]
        self.time_curve.setData(self.history_t, self.history_v)
        self.next_measure = time.monotonic() + max(self.measure_period.value(), self.pause.value()) / 1000

    def adc_reply(self, r):
        self.measure_value.setText(f"ADC: {r['value']:.2f} dBFS")
        append(self.measure_table, [datetime.now().strftime('%H:%M:%S'), self.state().get('freq', 0) / 1000, r['value'], 'dBFS, средняя мощность IQ'])

    def measure_adc(self):
        self.require_rx()
        self.ensure_idle()
        self.send(0x6d, (self.channel(),), self.adc_reply)

    def start_measure_series(self):
        self.require_rx()
        self.ensure_idle()
        self.repeat_measure = True
        self.next_measure = 0

    def stop_measure_series(self):
        self.repeat_measure = False

    def range_values(self):
        start, stop = round(self.range_start.value() * 1000), round(self.range_stop.value() * 1000)
        if start > stop:
            raise ValueError('Начало диапазона больше конца')
        d = self.descriptor()
        if d and (start * 1000 < d['frequency_min_hz'] or stop * 1000 > d['frequency_max_hz']):
            raise ValueError('Диапазон выходит за возможности SDR')
        return start, stop

    def range_max(self):
        self.require_rx()
        self.ensure_idle()
        start, stop = self.range_values()
        def done(r):
            self.state()['freq'] = stop
            self.state().pop('rate', None)  # standard command may lazily configure RX
            self.state().pop('bw', None)
            self.render_applied()
            self.clear_spectrum()
            self.measure_value.setText(f"Максимум: {r['frequency_khz']/1000:.3f} МГц · {r['power']:.2f} dB")
            append(self.measure_table, [datetime.now().strftime('%H:%M:%S'), r['frequency_khz']/1000, r['power'], 'dB, максимум диапазона'])
        self.send(3, (self.channel(), start, stop), done)

    def start_sweep(self):
        self.require_rx()
        self.ensure_idle()
        start, stop = self.range_values()
        step = round(self.range_step.value() * 1000)
        count = (stop - start) // step + 1
        if count > 20000:
            raise ValueError('Слишком много точек: максимум 20000. Увеличьте шаг.')
        self.sweep_points = list(range(start, stop + 1, step))
        if self.sweep_points[-1] != stop:
            self.sweep_points.append(stop)
        self.sweep_values = []
        self.sweep_running = True
        self.sweep_generation += 1
        self.sweep_progress.setRange(0, len(self.sweep_points))
        self.sweep_progress.setValue(0)
        self.sweep_curve.clear()

    def stop_sweep(self):
        self.sweep_running = False
        self.sweep_generation += 1

    def sweep_next(self):
        generation = self.sweep_generation
        khz = self.sweep_points[len(self.sweep_values)]
        def done(r):
            self.state()['freq'] = khz
            self.render_applied()
            self.clear_spectrum()
            if generation != self.sweep_generation:
                return
            self.sweep_values.append(r['power'])
            self.sweep_curve.setData(np.array(self.sweep_points[:len(self.sweep_values)]) / 1000, self.sweep_values)
            self.sweep_progress.setValue(len(self.sweep_values))
            if len(self.sweep_values) == len(self.sweep_points):
                self.sweep_running = False
                self.note('Пошаговый проход завершён')
        self.send(2, (self.channel(), khz), done)

    def start_detector(self):
        self.require_rx()
        self.ensure_idle()
        start, stop = round(self.det_start.value() * 1000), round(self.det_stop.value() * 1000)
        if start > stop:
            raise ValueError('Начало диапазона больше конца')
        d = self.descriptor()
        if d and not (d['frequency_min_hz'] <= start * 1000 <= stop * 1000 <= d['frequency_max_hz']):
            raise ValueError('Диапазон выходит за возможности SDR')
        fft = int(self.det_fft.currentText())
        if 2 * (self.training.value() + self.guard.value()) + 1 > fft:
            raise ValueError('Training + Guard не помещаются в FFT')
        if self.job and not self.det_terminal:
            raise ValueError('Предыдущее задание ещё не подтверждено завершённым. Возобновите опрос.')
        antenna = self.antenna.currentData()
        args = (self.channel(), antenna, 1, start, stop, self.dwell.value(), fft,
                round(self.threshold.value() * 100), self.pfa.value(), self.training.value(), self.guard.value())
        def done(r):
            self.job = r['job_id']
            self.det_candidates = []
            self.det_total = None
            self.det_offset = 0
            self.det_complete = False
            self.det_terminal = False
            self.det_poll = True
            self.next_poll = 0
            self.render_candidates()
            self.invalidate_rx()  # detector chooses its own sample rate, bandwidth and tuning
            self.det_label.setText(f"Задание #{self.job} · антенна {r['antenna_id']} · опрос…")
        self.send(0x72, args, done)

    def resume_detector(self):
        self.ensure_idle(allow_job=True)
        if not self.job:
            raise ValueError('Нет известного job ID в этой сессии')
        if self.det_complete:
            self.det_offset = 0
            self.det_candidates = []
            self.det_total = None
        self.det_poll = True
        self.next_poll = 0

    def stop_detector_poll(self):
        self.det_poll = False
        self.det_label.setText(self.det_label.text() + ' · опрос остановлен; задание на узле не отменено')

    def poll_detector(self):
        self.send(0x73, (self.job, self.det_offset), self.detector_reply, checked=False)

    def detector_reply(self, r):
        status = r['status']
        self.det_progress.setValue(r['progress'])
        self.det_label.setText(f"Задание #{r['job_id']} · {p.STATES[r['state']]} · {r['progress']/10:.1f}% · антенна {r['antenna_id']} · {len(self.det_candidates)}/{r['total']} · {p.STATUS[status]}")
        if status or r['state'] == 3:
            self.det_poll = False
            self.det_complete = False
            self.det_terminal = r['state'] in (2, 3)
            self.note('Результат детектора неполный / ошибочный: ' + p.STATUS[status])
            return
        if r['state'] in (0, 1):
            # While running candidates may be merged/reordered. Start pagination only after completion.
            self.det_offset = 0
            self.next_poll = time.monotonic() + max(self.poll_period.value(), self.pause.value()) / 1000
            return
        if self.det_total is None:
            self.det_total = r['total']
        if self.det_total != r['total'] or r['offset'] != len(self.det_candidates):
            raise ValueError('Изменился полный набор кандидатов; результат неполный')
        if not r['candidates'] and len(self.det_candidates) < r['total']:
            raise ValueError('Пустая страница до конца набора кандидатов')
        self.det_candidates.extend(r['candidates'])
        self.det_offset = len(self.det_candidates)
        self.det_complete = self.det_offset == self.det_total
        self.det_terminal = True
        self.render_candidates()
        if self.det_complete:
            self.det_poll = False
            self.det_label.setText(f"Задание #{self.job} · COMPLETE · получены все {self.det_total} кандидатов")
        self.next_poll = time.monotonic() + self.pause.value() / 1000

    def render_candidates(self, *unused):
        self.det_table.setRowCount(0)
        self.visible_candidates = [c for c in self.det_candidates if c[3] / 100 >= self.snr_filter.value()]
        for center, width, power, snr in self.visible_candidates:
            append(self.det_table, [f'{center/1000:.3f}', width, f'{power/100:.2f}', f'{snr/100:.2f}'], limit=16384)
        a = np.array(self.visible_candidates, dtype=float).reshape(-1, 4)
        self.det_dots.setData(a[:, 0] / 1000, a[:, 2] / 100)
        self.det_widths.setData(x=a[:, 0]/1000, y=a[:, 2]/100, left=a[:, 1]/2000, right=a[:, 1]/2000, pen=pg.mkPen('#ffd24a'))

    def tune_candidate(self):
        self.ensure_idle()
        index = self.det_table.currentRow()
        if index < 0:
            raise ValueError('Выберите кандидата')
        self.freq.setValue(self.visible_candidates[index][0] / 1000)
        self.require_rx()
        self.send(0x64, (self.channel(), self.visible_candidates[index][0]), self.setting_reply('freq'))

    def check_commutator(self):
        self.ensure_idle()
        self.comm_table.setRowCount(0)
        def done(r):
            append(self.comm_table, [p.NAMES[r['opcode']], p.STATUS[r['status']], 'Не подтверждено; интерфейс управления отключён'])
        self.send(0xc8, (self.board_channel.value(), self.board_antenna.value()), done, checked=False)
        self.send(0xc9, (self.board_channel.value(), self.board_path.value()), done, checked=False)

    def stop_automation(self):
        self.batch_busy = False
        self.batch_generation += 1
        self.stop_stream()
        self.stop_sweep()
        self.repeat_measure = False
        self.det_poll = False

    def tick(self):
        if self.server:
            for _ in range(150):
                try:
                    event = self.server.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.handle_event(event)
                except (ValueError, OSError, RuntimeError, KeyError, queue.Full) as error:
                    self.stop_automation()
                    self.errors += 1
                    self.note('Ошибка обработки: ' + str(error))
        now = time.monotonic()
        if self.pending or self.batch_busy or not self.peer or not self.server:
            return
        try:
            if now < getattr(self, 'next_command', 0):
                return
            if self.det_poll and now >= self.next_poll:
                self.poll_detector()
            elif self.stream_mode and now >= self.next_stream:
                self.request_iq()
            elif self.sweep_running:
                self.sweep_next()
            elif self.repeat_measure and now >= self.next_measure:
                self.send_measure()
        except (ValueError, OSError, RuntimeError, queue.Full) as error:
            self.stop_automation()
            self.note('Операция остановлена: ' + str(error))
        age = '—' if self.last_answer is None else f'{now - self.last_answer:.1f} с'
        self.statusBar().showMessage(f'TX {self.tx_count} · RX {self.rx_count} · ошибок {self.errors} · последний ответ {age} назад' + (' · DEMO' if self.demo else ''))
        if self.last_answer is not None and now - self.last_answer > 10:
            self.connection.setText('Нет свежих ответов (>10 с)')

    def handle_event(self, e):
        kind = e['kind']
        if kind == 'listening':
            self.connection.setText(f"Ожидание узла · UDP {e['port']}")
            self.note(f"UDP сервер слушает {self.bind.text()}:{e['port']}")
            if self.demo:
                from .demo import DemoNode
                self.demo_node = DemoNode(('127.0.0.1', e['port']))
                self.demo_node.start()
        elif kind == 'node':
            peer = e['peer']
            new = peer not in self.nodes
            self.nodes[peer] = e['node']
            if new:
                self.node_combo.addItem(f"Узел {e['node']['node_id']} · {peer[0]}:{peer[1]}", peer)
                self.note(f"Рукопожатие принято: узел {e['node']['node_id']}")
            elif peer == self.peer:
                # Re-registration may be a restarted node. Invalidate cached hardware state.
                self.stop_automation()
                self.invalidate_rx()
                self.job = None
                self.det_terminal = True
                self.det_complete = False
                self.active = 255
                self.frontends = []
                self.unsupported = {item for item in self.unsupported if item[0] != peer}
                self.render_applied()
                self.note('Повторное рукопожатие: настройки RX сброшены в интерфейсе; обновите VER / SDR.')
        elif kind == 'wire':
            self.tx_count += e['direction'] == 'TX'
            self.rx_count += e['direction'] == 'RX'
            raw = e['raw']
            rid = int.from_bytes(raw[:4], 'little')
            op = raw[4]
            if len(self.wires) >= 1000:
                self.wires.pop(0)
            self.wires.append(raw[:10] if op == 0x70 else raw[:256])
            append(self.wire_table, [datetime.now().strftime('%H:%M:%S.%f')[:-3], e['direction'],
                                    f"{e['peer'][0]}:{e['peer'][1]}", f'0x{rid:08X}', p.NAMES.get(op, hex(op)), len(raw)], 1000)
        elif kind in ('reply', 'error'):
            item = self.pending.pop(e['token'], None)
            if item is None:
                return
            callback, op, args, peer, key, checked = item
            self.next_command = time.monotonic() + self.pause.value() / 1000
            if kind == 'error':
                self.errors += 1
                self.stop_automation()
                self.note(e['message'])
                # No claim that a timed out write failed; successful late responses are ignored.
                if peer == self.peer and op in (2, 3, 5, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x72, 0xde):
                    self.invalidate_rx()
                return
            if peer != self.peer:
                return
            self.last_answer = time.monotonic()
            self.connection.setText(f"Есть связь · {e['elapsed_ms']:.0f} мс")
            r = e['result']
            status = r['status']
            self.note(f"{p.NAMES[op]} · {p.STATUS[status]} · {e['elapsed_ms']:.0f} мс")
            if status == 8 and op in (0x66, 0x67):
                self.unsupported.add((peer, key[1], op))
                self.render_applied()
            if checked and status:
                self.errors += 1
                self.stop_automation()
                if op in (0x69, 0x72):
                    self.invalidate_rx()
                return
            if callback:
                callback(r)
        elif kind == 'notice':
            self.note(e['message'])
        elif kind == 'fatal':
            self.note('Ошибка сервера: ' + e['message'])
            self.stop_server()

    def show_packet(self, *unused):
        index = self.wire_table.currentRow()
        if self.hex.isChecked() and 0 <= index < len(self.wires):
            self.packet.setPlainText(self.wires[index].hex(' ') + '\nIQ payload скрыт; прочие пакеты ограничены 256 байтами.')
        else:
            self.packet.clear()

    def clear_wire(self):
        self.wires.clear()
        self.wire_table.setRowCount(0)
        self.packet.clear()

    def save_log(self):
        path, _ = W.QFileDialog.getSaveFileName(self, 'Сохранить лог', 'scanner.log', 'Log (*.log)')
        if path:
            Path(path).write_text(self.log.toPlainText(), encoding='utf-8')

    def export_table(self, t):
        path, _ = W.QFileDialog.getSaveFileName(self, 'Экспорт CSV', 'results.csv', 'CSV (*.csv)')
        if path:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.writer(f)
                w.writerow([t.horizontalHeaderItem(j).text() for j in range(t.columnCount())])
                for i in range(t.rowCount()):
                    w.writerow([t.item(i, j).text() if t.item(i, j) else '' for j in range(t.columnCount())])

    def export_data(self, headers, data, name):
        path, _ = W.QFileDialog.getSaveFileName(self, 'Экспорт CSV', name, 'CSV (*.csv)')
        if path:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.writer(f)
                w.writerow(headers)
                w.writerows(data)

    def export_spectrum(self):
        if self.fft_axis is None:
            raise ValueError('Нет спектра для экспорта')
        self.export_data(['frequency_mhz', 'fft_bin_dbfs'], zip(self.fft_axis, self.last_fft), 'spectrum.csv')

    def export_sweep(self):
        self.export_data(['frequency_mhz', 'relative_power_db'], zip(np.array(self.sweep_points)[:len(self.sweep_values)] / 1000, self.sweep_values), 'sweep.csv')

    def export_detector(self):
        self.export_data(['center_khz', 'bandwidth_khz', 'power_cdbfs', 'snr_cdb', 'complete'],
                         [(*c, self.det_complete) for c in self.det_candidates], 'detector.csv')

    def export_png(self, plot_widget):
        path, _ = W.QFileDialog.getSaveFileName(self, 'Экспорт графика', 'plot.png', 'PNG (*.png)')
        if path:
            pg.exporters.ImageExporter(plot_widget.plotItem).export(path)

    def closeEvent(self, event):
        self.stop_server()
        event.accept()
