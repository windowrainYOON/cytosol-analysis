"""Smoke test for a built app: ``"Cytosol Viewer" --selftest OUT_DIR``.

Runs the main code paths on a synthetic two-channel image (readers import,
LUT/TIFF export, cell ROI detection and ImageJ export, image-ID pairing of
exports, figure export, the main
window) so a packaged build can be checked without a real data file.
Writes the outputs and ``selftest.log`` into OUT_DIR; exit code 0 = passed.
"""

import os
import sys
import traceback
from pathlib import Path

import numpy as np


def ndi_fill(m):
    from scipy import ndimage

    return ndimage.binary_fill_holes(m)


def _synthetic_item():
    from .io import Image
    from .lut import ImageItem

    yy, xx = np.mgrid[0:256, 0:256]
    nuc = np.zeros((256, 256), np.float32)
    bg = np.full((256, 256), 5, np.float32)
    for cy, cx in ((70, 70), (70, 180), (180, 120)):
        r2 = (yy - cy) ** 2 + (xx - cx) ** 2
        nuc[r2 < 15 ** 2] = 1000
        bg[r2 < 45 ** 2] = 60
    rng = np.random.default_rng(0)
    data = np.stack([nuc, bg])[:, None] + rng.normal(0, 3, (2, 1, 256, 256))
    image = Image(data=np.clip(data, 0, None).astype(np.uint16), channels=['DAPI', 'GFP'],
                  voxel_size_um={'Z': None, 'Y': 0.2, 'X': 0.2},
                  colors=[(0.0, 0.3, 1.0), (0.0, 1.0, 0.0)],
                  metadata={'image_id': 'SELF-TEST-0001'})
    item = ImageItem(path=Path('selftest.tif'), image=image, label='selftest')
    item.reset_luts()
    item.add_crop(10, 10, 120, 120)
    return item


def _synthetic_tcf(path, nt=2):
    """Tiny Tomocube-like TCF: 3D RI (+2DMIP) and a 2-channel 3DFL on another grid."""
    import h5py

    rng = np.random.default_rng(1)
    with h5py.File(path, 'w') as f:
        ht = f.create_group('Data/3D')
        ht.attrs.update(SizeX=64, SizeY=60, SizeZ=12, ResolutionX=0.2, ResolutionY=0.2,
                        ResolutionZ=0.5, RIMin=1.33, RIMax=1.40)
        mip = f.create_group('Data/2DMIP')
        mip.attrs.update(SizeX=64, SizeY=60, ResolutionX=0.2, ResolutionY=0.2)
        fl = f.create_group('Data/3DFL')
        fl.attrs.update(SizeX=48, SizeY=45, SizeZ=5, ResolutionX=0.2667, ResolutionY=0.2667,
                        ResolutionZ=0.6, OffsetZ=3.0)
        for c, col in enumerate(((0, 255, 0), (255, 0, 255))):
            g = fl.create_group(f'CH{c}')
            g.attrs.update(ColorR=col[0], ColorG=col[1], ColorB=col[2],
                           Excitation=0.47 + c / 10, Emission=0.52 + c / 10)
        for t in range(nt):
            name = f'{t:06d}'
            vol = (13300 + rng.integers(0, 700, (12, 60, 64))).astype(np.uint16)
            ht.create_dataset(name, data=vol).attrs['Time'] = 60.0 * t
            mip.create_dataset(name, data=vol.max(0)).attrs['Time'] = 60.0 * t
            for c in range(2):
                d = fl[f'CH{c}'].create_dataset(
                    name, data=rng.integers(0, 4000, (5, 45, 48)).astype(np.uint16))
                d.attrs['Time'] = 60.0 * t


def _frap_item(label, mobile=0.7, k=0.15, file_roi=False, seed=0, drift=None):
    """Time series with condensates; one is bleached at frame 6 and recovers
    as (1 - mobile) + mobile * (1 - exp(-k t)) of its pre-bleach signal.
    drift: (x, y) px per frame the whole field moves by."""
    from scipy import ndimage as ndi

    from .imageinfo import BleachRoi
    from .io import Image
    from .lut import ImageItem

    rng = np.random.default_rng(seed)
    H, W, T, bf = 160, 180, 24, 5
    yy, xx = np.mgrid[0:H, 0:W]
    base = np.full((H, W), 100.0)
    for cx, cy, r in ((90, 80, 20), (40, 40, 10), (140, 125, 7)):
        base += 900 * ((xx - cx) ** 2 + (yy - cy) ** 2 <= r * r)
    spot = (xx - 98) ** 2 + (yy - 80) ** 2 <= 5 ** 2
    times = np.arange(T) * 2.0
    frames = []
    for t in range(T):
        img = base.copy()
        if t >= bf:
            frac = 0.1 + mobile * 0.9 * (1 - np.exp(-k * (times[t] - times[bf])))
            img[spot] = 100 + (img[spot] - 100) * frac
        if drift is not None:
            img = ndi.shift(ndi.gaussian_filter(img, 1.0), (drift[1] * t, drift[0] * t), order=1, mode='nearest')
        frames.append((img + rng.normal(0, 4, (H, W)))[None, None].astype(np.float32))
    image = Image(frames[0], ['mCherry'], {'Z': None, 'Y': 0.1, 'X': 0.1},
                  times=list(times), loader=lambda t: frames[t],
                  metadata={'image_id': f'FRAP-{label}'})
    if file_roi:
        a = np.linspace(0, 2 * np.pi, 64, endpoint=False)
        image.metadata['bleach_rois'] = [BleachRoi('Region 1', 'circle',
                                                   [np.c_[98.5 + 5.5 * np.cos(a), 80.5 + 5.5 * np.sin(a)]])]
        image.metadata['bleach'] = {'frames_after': [bf]}
    item = ImageItem(path=Path(f'{label}.czi'), image=image, label=label)
    item.reset_luts()
    return item


def run(out_dir) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    log = []
    ok = True

    only = os.environ.get('CYTOSOL_SELFTEST_ONLY')  # run just these steps (comma separated)
    # the user's own preferences (initial values, TCF alignment) stay untouched and unused
    try:
        from PySide6.QtCore import QSettings

        from .settings import view_settings
        prefs = out / 'preferences.ini'
        if prefs.exists():
            prefs.unlink()
        view_settings.use_store(QSettings(str(prefs), QSettings.Format.IniFormat))
        # checks read the Korean texts: the self-test runs in Korean whatever the system language
        from . import i18n
        i18n.install()
        i18n.set_language('ko')
    except Exception:
        traceback.print_exc()

    # an exception inside a Qt event handler (paintEvent, …) only prints a
    # traceback: count it as a failure of the step it happened in
    uncaught = []
    prev_hook = sys.excepthook

    def hook(kind, value, tb):
        uncaught.append(''.join(traceback.format_exception(kind, value, tb)))
        prev_hook(kind, value, tb)

    sys.excepthook = hook

    def step(name, fn):
        nonlocal ok
        if only and name not in only.split(','):
            return
        del uncaught[:]
        try:
            res = fn()
            if uncaught:
                raise AssertionError(f'{len(uncaught)} exception(s) in Qt event handlers:\n{uncaught[0]}')
            log.append(f'ok    {name}' + (f': {res}' if res is not None else ''))
        except Exception:
            ok = False
            log.append(f'FAIL  {name}\n{traceback.format_exc()}')

    def readers():
        import czifile, h5py, imagecodecs, oirfile, roifile, tifffile, xarray  # noqa: F401
        return f'h5py {h5py.__version__}, hdf5 {h5py.version.hdf5_version}'

    def hdf5_unicode_path():
        import h5py
        p = out / '한글 경로 테스트.h5'
        with h5py.File(p, 'w') as f:
            f['x'] = np.arange(3)
        with h5py.File(p, 'r') as f:
            return int(f['x'][()].sum())

    def preferences_step():
        """Preferences: TCF alignment out of the sidebar, initial values of
        the markers and the tabs saved and used by a new window / 새 프로젝트."""
        from PySide6.QtWidgets import QApplication, QLabel

        from .app import MainWindow
        from .settings import PreferencesDialog, view_settings
        app = QApplication.instance() or QApplication([sys.argv[0]])
        win = MainWindow()
        if hasattr(win, 'align_tcf') or 'HT와 FL' in ' '.join(
                w.text() for w in win.sidebar.findChildren(QLabel)):
            raise AssertionError('TCF alignment option still in the sidebar')
        if not view_settings.flag('align_tcf'):
            raise AssertionError('TCF alignment not on by default')
        dlg = PreferencesDialog(win)
        dlg.flags['align_tcf'].setChecked(False)
        if view_settings.flag('align_tcf'):
            raise AssertionError('TCF alignment preference not stored')
        dlg.flags['align_tcf'].setChecked(True)
        # marker initial values (an automatic value switched off = a fixed value)
        dlg.markers.sb_len.auto_box.setChecked(False)
        dlg.markers.sb_len.setValue(25)
        dlg.markers.sb_font.setValue(31)
        st = view_settings.defaults('markers')
        if not st or st['state']['sb_len']['value'] != 25:
            raise AssertionError(f'marker initial values not stored: {st}')
        # tab initial values
        win.bands_panel.band_n.setValue(7)
        win.particle_panel.measure.stat_boxes['Max'].setChecked(True)
        dlg.save_tab_defaults()
        dlg.close()
        win.bands_panel.band_n.setValue(3)
        win2 = MainWindow()
        app.processEvents()
        if win2.markers.sb_len.value() != 25 or win2.markers.sb_font.value() != 31:
            raise AssertionError('new window did not start with the marker initial values')
        if win2.bands_panel.band_n.value() != 7 \
                or not win2.particle_panel.measure.stat_boxes['Max'].isChecked():
            raise AssertionError('new window did not start with the tab initial values')
        win.set_dirty(False)
        win.new_project()
        if win.bands_panel.band_n.value() != 7:
            raise AssertionError('새 프로젝트 did not start with the tab initial values')
        dlg = PreferencesDialog(win)
        if dlg.markers.sb_len.value() != 25 or not dlg.clear_tabs_btn.isEnabled():
            raise AssertionError('Preferences did not show the stored initial values')
        dlg.clear_tab_defaults()
        dlg.reset_markers()
        if view_settings.defaults('tabs') or view_settings.defaults('markers'):
            raise AssertionError('initial values not cleared')
        dlg.close()
        for w in (win, win2):
            w.set_dirty(False)
            w.close()
            w.deleteLater()
        app.processEvents()
        return 'TCF option, marker + tab initial values'

    def design_system():
        """Apple HIG design system (cytosol/theme.py): semantic colours and text
        styles instead of fixed values, no box in a box, StatusIndicator,
        destructive actions with 취소 as the default."""
        from PySide6.QtGui import QPalette
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QGroupBox, QLabel,
                                       QPushButton, QSizePolicy, QWidget)

        from . import hig_widgets, theme
        from .app import MainWindow
        app = QApplication.instance() or QApplication([sys.argv[0]])
        theme.apply(app)
        from . import hig_style
        if not app.property('hig_applied'):
            raise AssertionError('design system not applied')
        want = theme.color('accent').name()
        if app.palette().color(QPalette.ColorRole.Highlight).name() != want:
            raise AssertionError('accent is not the Highlight role')
        sheet = app.styleSheet()
        for part in ('QPushButton[hig_prominent="true"]', 'QGroupBox', 'QCheckBox::indicator',
                     'QAbstractSpinBox::up-button', 'QTabBar::tab:selected',
                     'QCheckBox[hig_switch="true"]', 'QCheckBox[hig_chip="true"]',
                     'QWidget#hig_sidebar'):
            if part not in sheet:
                raise AssertionError(f'style sheet lacks {part}')
        for scheme in ('light', 'dark'):
            icons = hig_style.icon_dir(scheme)
            import re
            if not (icons / 'switch_on.svg').exists() or re.search(
                    r'#[0-9a-fA-F]{6}', hig_style.stylesheet(scheme)):
                raise AssertionError(f'{scheme}: icons / token colours in the style sheet')
        for name in ('light', 'dark'):
            p = theme.palette(name)
            if p.color(QPalette.ColorRole.WindowText).name() != theme.TOKENS[name]['label']:
                raise AssertionError(f'{name}: label token not WindowText')
        win = MainWindow()
        win.resize(1400, 900)
        win.show()
        for key in list(win.tab_pages):
            win.show_tab(key)
        app.processEvents()
        try:
            def boxed(w):
                p = w.parentWidget()
                while p is not None:
                    if isinstance(p, QGroupBox):
                        return True
                    p = p.parentWidget()
                return False
            nested = [g.title() for g in win.findChildren(QGroupBox) if boxed(g)]
            if nested:
                raise AssertionError(f'box in a box: {nested}')
            fixed = [w.objectName() or type(w).__name__ for w in win.findChildren(QWidget)
                     if 'gray' in w.styleSheet() or '#b3' in w.styleSheet()]
            if fixed:
                raise AssertionError(f'fixed colours in style sheets: {fixed[:5]}')
            hints = [w for w in win.findChildren(QLabel) if w.property('hig_secondary')]
            if not hints or hints[0].palette().color(QPalette.ColorRole.WindowText).rgba() \
                    != theme.color('label-secondary').rgba():
                raise AssertionError('hint labels not label-secondary')
            red = theme.color('red').name()
            danger = [b for b in win.findChildren(QPushButton) if b.property('hig_destructive')]
            from PySide6.QtGui import QAction as _QA
            danger_acts = [a for a in win.findChildren(_QA) if a.property('hig_destructive')]
            # the image list's context menu ends with the red remove
            from .app import MainWindow as _MW
            w2 = _MW()  # (own window: an image added here would change the checks below)
            w2._add_item(_synthetic_item())
            w2.file_list.setCurrentRow(0)
            lm = w2.list_menu(w2.file_list.topLevelItem(0))
            danger_acts += [a for a in lm.actions() if a.property('hig_destructive')]
            lm.deleteLater()
            w2.set_dirty(False)
            w2.close()
            w2.deleteLater()
            if not danger_acts or any(  # (no destructive push button left since the Crop tab went)
                    b.palette().color(QPalette.ColorRole.ButtonText).name() != red for b in danger):
                raise AssertionError(f'destructive buttons: {[b.text() for b in danger]}')
            # 세포질 ROI editing: icon buttons only, the text in the tool tip
            from .hig_widgets import IconButton
            rp = win.roi_panel
            edit = list(rp.tool_btns.values()) + list(rp.edit_buttons.values())
            bad = [b.text() or b.toolTip() for b in edit
                   if not isinstance(b, IconButton) or b.icon().isNull() or not b.toolTip()]
            if bad:
                raise AssertionError(f'ROI edit buttons without icon / tool tip: {bad}')
            if rp.edit_buttons['delete'].property('hig_icon_token') != 'red':
                raise AssertionError('ROI delete icon not red')
            # Toggle: label before the switch; Select: no box, as wide as its content
            sws = [b for b in win.findChildren(QCheckBox) if b.property('hig_switch')]
            if not sws or any(b.layoutDirection() != Qt.LayoutDirection.RightToLeft for b in sws):
                raise AssertionError('switches: label must come before the switch')
            combos = [cb for cb in win.findChildren(QComboBox) if not cb.isEditable()]
            if not combos or any(cb.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Maximum
                                 for cb in combos):
                raise AssertionError('select pop-ups must fit their content')
            # settings rows: title leading, control at the row end, stepper
            # text leading, a hairline between rows
            from PySide6.QtWidgets import QAbstractSpinBox, QFormLayout
            mp = win.markers
            spins = [b for b in win.findChildren(QAbstractSpinBox)]
            if any(not b.alignment() & Qt.AlignmentFlag.AlignLeft for b in spins):
                raise AssertionError('stepper text must be left-aligned')
            win.right_tabs.setCurrentWidget(win.marker_tab)
            app.processEvents()
            form = mp.sb.layout()
            if not isinstance(form, QFormLayout) or not form.property('hig_settings') \
                    or not form.labelAlignment() & Qt.AlignmentFlag.AlignLeft:
                raise AssertionError('marker card is not a settings card')
            fld = form.itemAt(0, QFormLayout.ItemRole.FieldRole).geometry()
            if form.contentsRect().right() - fld.right() > 2:
                raise AssertionError('settings control not at the row end')
            # one row height per card; slider rows: slider + plain number field
            hs = {form.itemAt(r, QFormLayout.ItemRole.LabelRole).geometry().height()
                  for r in range(form.rowCount())
                  if form.itemAt(r, QFormLayout.ItemRole.LabelRole) is not None
                  and form.itemAt(r, QFormLayout.ItemRole.LabelRole).widget().isVisible()}
            if len(hs) != 1 or min(hs) < theme.SETTINGS_ROW_H:
                raise AssertionError(f'marker rows of different heights: {hs}')
            rp_t = win.roi_panel.thr['nuc']
            if not rp_t['spin'].property('hig_plain') \
                    or rp_t['spin'].parentWidget() is not rp_t['slider'].parentWidget():
                raise AssertionError('threshold: slider and plain number field on one row')
            # 자동 = special value: the switch hides the field, off brings a value back
            box = mp.sb_font.auto_box
            box.setChecked(False)
            if mp.sb_font.value() <= mp.sb_font.minimum() or mp.sb_font.isHidden():
                raise AssertionError('auto value switch off: no manual value')
            box.setChecked(True)
            if mp.sb_font.value() != mp.sb_font.minimum() or not mp.sb_font.isHidden():
                raise AssertionError('auto value switch on: field not hidden')
            # 자동 / 수동 modes: a switch, only the chosen inputs shown
            win.show_tab('particle_tab')
            pp = win.particle_panel
            pp.method_combo.setCurrentIndex(2)
            app.processEvents()
            if not pp.thr_manual.isChecked() or pp.spot_k.isVisibleTo(pp) \
                    or not pp.thr_spin.isVisibleTo(pp) or pp.noise.isVisibleTo(pp):
                raise AssertionError('particle 수동: only the threshold row should show')
            pp.method_combo.setCurrentIndex(0)
            app.processEvents()
            if pp.thr_spin.isVisibleTo(pp) or pp.spot_k.isVisibleTo(pp) \
                    or not pp.noise.isVisibleTo(pp) or not pp.calib_btn.isVisibleTo(pp):
                raise AssertionError('particle 자동 (유의성): noise + 기준 rows only')
            pp.method_combo.setCurrentIndex(1)
            app.processEvents()
            if pp.thr_spin.isVisibleTo(pp) or not pp.spot_k.isVisibleTo(pp) or pp.noise.isVisibleTo(pp):
                raise AssertionError('particle 점 모양 강조: only the spot rows should show')
            # particle 검출 자동화: the diameter only behind 세부 설정
            if pp.spot_size.isVisibleTo(pp) or not pp.details_btn.isVisibleTo(pp):
                raise AssertionError('particle 검출 자동화: diameter shown / no 세부 설정')
            pp.set_details_open(True)
            if not pp.spot_size.isVisibleTo(pp) or not pp.spot_size.isEnabled():
                raise AssertionError('particle 세부 설정: diameter not editable')
            pp.spot_size.setValue(0.6)
            if not pp.size_reset.isVisibleTo(pp):
                raise AssertionError('particle diameter set by hand: no reset glyph')
            pp.size_reset.click()
            pp.set_details_open(False)
            pp.method_combo.setCurrentIndex(0)
            rpn = win.roi_panel
            rpn.mode_combo.setCurrentIndex(1)
            if not rpn.manual_mode():
                raise AssertionError('ROI 검출 방식 pop-up does not pick the manual page')
            rpn.mode_combo.setCurrentIndex(0)
            # 검출 자동화 (v0.58): one switch; detail rows behind 세부 설정 (all
            # editable there; an edited value is the user's own, the rest stay
            # automatic); off shows every row, no per-value 자동 switch anywhere
            win.show_tab('roi_tab')
            app.processEvents()
            shown = lambda w: w.isVisibleTo(rpn)  # noqa: E731
            if not rpn.detect_auto.isChecked() or shown(rpn.smooth) or shown(rpn.thr_view) \
                    or shown(rpn.fit_size) or shown(rpn.min_cell) or not shown(rpn.sat) \
                    or not shown(rpn.edge_combo) or not shown(rpn.details_btn):
                raise AssertionError('검출 자동화 on: wrong rows shown')
            if not rpn.fit_size.isChecked() or rpn.edge_combo.currentData() != 'exclude':
                raise AssertionError('검출 자동화 initial values (split/merge on, frame cells excluded)')
            if any(b.isVisibleTo(rpn) for b in rpn._autos()):
                raise AssertionError('a per-value 자동 switch is shown')
            rpn.set_details_open(True)
            if not shown(rpn.smooth) or not rpn.smooth.isEnabled() or not rpn.min_cell.isEnabled():
                raise AssertionError('세부 설정: detail values hidden or locked')
            rpn.window().activateWindow()
            QApplication.processEvents()
            rpn.smooth.setFocus()
            rpn.smooth.setValue(1.3)
            if rpn.val_auto[rpn.smooth].isChecked() or not rpn.val_auto[rpn.neck_max].isChecked() \
                    or rpn.params().smooth_um != 1.3:
                raise AssertionError('세부 설정: edited value not the user\'s own')
            lab = rpn.mode_tabs.widget(0).layout().labelForField(rpn.smooth.parentWidget())
            if lab is None or '수정됨' not in lab.text():
                raise AssertionError('edited value not marked')
            rpn.detect_auto.click()  # off: every value shown, the user's own
            if rpn.detect_auto.isChecked() or not shown(rpn.smooth) or not shown(rpn.min_cell) \
                    or shown(rpn.details_btn) or any(b.isChecked() for b in rpn._autos()):
                raise AssertionError('검출 자동화 off: not every value shown / manual')
            rpn.detect_auto.click()  # on again: every value automatic
            if not all(b.isChecked() for b in rpn._autos()) or abs(rpn.smooth.value() - 0.8) > 1e-9 \
                    or shown(rpn.smooth):
                raise AssertionError('검출 자동화 on again: values not automatic / rows shown')
            rpn.setFocus()
            win.right_tabs.setCurrentWidget(win.marker_tab)
            app.processEvents()
            lines = mp.sb.findChild(theme.RowLines)
            if lines is None or len(lines.lines()) < 5:
                raise AssertionError('no hairlines between settings rows')
            qss = hig_style.stylesheet('light')
            if 'select_cap' not in qss:
                raise AssertionError('select cap missing from the style sheet')
            for key, (page, title) in win.tab_pages.items():
                n = sum(1 for b in page.findChildren(QPushButton) if b.property('hig_prominent'))
                if n > 2:
                    raise AssertionError(f'{title}: {n} prominent buttons (max 2)')
            box, act = theme.destructive_alert(win, '삭제', '지울까요?', '삭제')
            if box.defaultButton() is act or box.escapeButton() is act:
                raise AssertionError('destructive alert: default must be 취소')
            box.deleteLater()
            lab = theme.StatusLabel('경고 문구', kind='warning')
            lab.resize(200, 30)
            img = lab.grab().toImage()
            dot = img.pixelColor(lab.PAD_X + lab.DOT // 2,
                                 lab.PAD_Y + lab.fontMetrics().height() // 2)
            if abs(dot.hue() - theme.color('orange').hue()) > 10:
                raise AssertionError(f'status dot colour {dot.name()}')
            lab.set_kind(None)
            if lab.contentsMargins().left():
                raise AssertionError('plain hint keeps the status margin')
            # left pane: the image list is last (nothing on the bottom edge),
            # the only button is 자동 그룹 (files come in by 파일 → 불러오기 / drop)
            ll = win.file_list.parentWidget().layout()
            if ll.itemAt(ll.count() - 1).widget() is not win.file_list:
                raise AssertionError('image list is not the last item of the left pane')
            btns = [b.text() for b in win.sidebar.findChildren(QPushButton)]
            if btns != ['자동 그룹']:
                raise AssertionError(f'left pane buttons: {btns}')
            # three regions (RegionLayout): raised sidebar / inspector, a
            # recessed canvas, no line between them, the sidebar's shade on the
            # canvas edge, the region margin inside each, no page painting its
            # own sheet over the region
            split = win.main_split
            if [split.widget(i) for i in range(3)] != [win.sidebar, win.view_stack.parentWidget(),
                                                        win.inspector]:
                raise AssertionError('regions are not sidebar | canvas | inspector')
            # v0.58: the sidebar is the window's layer, canvas and inspector
            # float on it as rounded boxes (inspector brightest, canvas a shade
            # darker), no shade between sidebar and canvas
            for sch in ('light', 'dark'):
                for gl in (False, True):
                    lv = [theme.region_color(r, sch, gl) for r in ('sidebar', 'canvas', 'inspector')]
                    lv = [c.lightnessF() * c.alphaF() for c in lv]
                    # 2026-11-10 owner choice: the inspector in the pages' light grey (may equal the canvas)
                    if not lv[0] < lv[1] <= lv[2]:
                        raise AssertionError(f'region layers out of order ({sch}, glass {gl}): {lv}')
                    if theme.region_shade(sch, gl):
                        raise AssertionError('sidebar shade on the canvas')
            # v0.58.1: with glass the sidebar adds no tint (same material as the
            # title bar) and the canvas view follows the glass once it is on
            if theme.region_color('sidebar', 'light', True).alpha() != 0:
                raise AssertionError('sidebar tints the glass')
            _g = theme._glass_on
            try:
                theme._glass_on = lambda: True
                theme.refresh_regions()
                if win.canvas.backgroundBrush().color().alpha() != 0:
                    raise AssertionError('canvas view keeps an opaque colour over the glass')
            finally:
                theme._glass_on = _g
                theme.refresh_regions()
            if 'separator' in sheet.split('/* ---- inset group')[0]:
                raise AssertionError('a line between the regions')
            for name in ('hig_content', 'hig_inspector'):
                block = sheet.split(f'QWidget#{name} {{')[1].split('}')[0]
                if f'border-radius: {theme.BOX_RADIUS}px' not in block:
                    raise AssertionError(f'{name} is not a rounded box')
            m = split.contentsMargins()
            if (m.left(), m.top(), m.right(), m.bottom()) != (0,) + (theme.BOX_GAP,) * 3:
                raise AssertionError('boxes do not float off the window edge')
            for lay in (win.sidebar.layout(), win.view_stack.parentWidget().layout()):
                m = lay.contentsMargins()
                if m.left() != theme.REGION_MARGIN or m.top() != theme.REGION_MARGIN:
                    raise AssertionError('region padding')
            from PySide6.QtWidgets import QScrollArea as _SA
            for i in range(win.right_tabs.count()):
                pg = win.right_tabs.widget(i)
                if isinstance(pg, _SA) and pg.widget().autoFillBackground():
                    raise AssertionError(f'page {win.right_tabs.tabText(i)} paints its own sheet')
            # selection controls: a switch only for the 자동 / 수동 choice
            from PySide6.QtWidgets import QCheckBox
            boxes = win.findChildren(QCheckBox)
            switches = [b for b in boxes if b.property('hig_switch')]
            wrong = [b.text() for b in switches if not theme.is_auto_choice(b)]
            chips = [b for b in boxes if b.property('hig_chip')]
            if wrong or not switches or not chips:
                raise AssertionError(f'switches {len(switches)} (not 자동: {wrong}), '
                                     f'chips {len(chips)}')
            # inspector: capsule chips mirror the pages; base tabs have no ×
            tabs = win.right_tabs
            if tabs.tabBar().isVisible() or tabs.chip_texts() != [
                    tabs.tabText(i) for i in range(tabs.count())]:
                raise AssertionError(f'chip tabs: {tabs.chip_texts()}')
            closable = [c.text() for c in tabs._chips() if c.closable]
            if closable[:1] == ['LUT'] or '마커' in closable or len(closable) != len(win.tab_pages):
                raise AssertionError(f'closable chips: {closable}')
            # toolbar icon buttons: glyph + tool tip
            for b in (win.zoom_btn, win.fit_btn):
                if b.icon().isNull() or not b.toolTip() or b.width() != 28:
                    raise AssertionError('toolbar icon button')
            # one grid line: every group of every page has the same padding
            from PySide6.QtWidgets import QScrollArea
            pads = set()
            for page in [tabs.widget(i) for i in range(tabs.count())]:
                inner = page.widget() if isinstance(page, QScrollArea) else page
                for g in inner.findChildren(QGroupBox):
                    if g.layout() is not None:
                        m = g.layout().contentsMargins()
                        pads.add((m.left(), m.right()))
            if pads != {theme.GROUP_MARGINS[0::2]}:
                raise AssertionError(f'group paddings differ: {pads}')
            return (f'{len(danger)} destructive buttons, {len(hints)} hint labels, '
                    f'{len(switches)} switches, {len(chips)} chips, '
                    f'style sheet {len(sheet)} chars')
        finally:
            win.dirty = False
            win.close()
            win.deleteLater()
            app.processEvents()

    item = _synthetic_item()

    export_item_files = []

    def tiff_export():
        from .lut import export_item
        export_item_files[:] = export_item(item, out / 'export', per_channel=True)
        return len(export_item_files)

    def time_series_export():
        from .io import Image
        from .lut import ImageItem, export_item
        from .render import TimeStampStyle
        frames = np.stack([item.image.data] * 3).astype(np.float32)
        image = Image(frames[0], list(item.channels), dict(item.image.voxel_size_um),
                      times=[0.0, 60.0, 120.0], loader=lambda t: frames[t])
        ts = ImageItem(path=Path('selftest_t.tif'), image=image, label='selftest_t')
        ts.reset_luts()
        files = export_item(ts, out / 'export_t', time=TimeStampStyle(bar=True))
        movies = export_item(ts, out / 'export_t_mp4', crops=False, raw_stack=False,
                             rgb_format='mp4', fps=5)
        if [Path(f).suffix for f in movies] != ['.mp4'] or Path(movies[0]).stat().st_size < 1000:
            raise AssertionError(f'MP4 export: {movies}')
        return f'{len(files)} files + {Path(movies[0]).name}, t restored to {ts.t}'

    def mp4_odd_size():
        import imageio_ffmpeg

        from .movie import write_mp4
        frames = [np.full((51, 77, 3), 40 * k, np.uint8) for k in range(4)]
        path = write_mp4(out / 'selftest_odd.mp4', frames, fps=2)
        reader = imageio_ffmpeg.read_frames(path)
        meta = next(reader)
        n = sum(1 for _ in reader)
        if n != 4 or tuple(meta['size']) != (78, 52):
            raise AssertionError(f'read back {n} frames of {meta["size"]}')
        return f'{n} frames {meta["size"]}, ffmpeg {imageio_ffmpeg.get_ffmpeg_version()}'

    def line_profile_step():
        import roifile
        from PIL import Image
        from . import imageid
        from .imageid import ID_KEY
        from .lineprofile import line_profile, read_line_roi, write_profile_csv
        from .profile_panel import save_profile_companions, save_profile_figure
        planes = item.planes()
        # across the nucleus at (70, 70): DAPI high in the middle, low at the ends
        prof = line_profile(planes, (30, 70, 110, 70), width=3, pixel_um=item.pixel_um,
                            channels=item.channels)
        mid = prof.values[0, len(prof.distance) // 2]
        if not (mid > 500 > prof.values[0, 0]) or not np.isclose(prof.length, 16.0):
            raise AssertionError(f'profile mid {mid}, ends {prof.values[0, 0]}, '
                                 f'length {prof.length}')
        write_profile_csv(out / 'selftest_profile.csv', prof)
        for ext in ('png', 'pdf'):
            save_profile_figure(out / f'selftest_profile.{ext}', prof,
                                [lut.color for lut in item.luts])
        roi_path, png_path = save_profile_companions(out / 'selftest_profile.png', item, prof)
        roi = roifile.ImagejRoi.fromfile(roi_path)
        if (roi.roitype != roifile.ROI_TYPE.LINE or roi.stroke_width != 3
                or not np.allclose([roi.x1, roi.y1, roi.x2, roi.y2], prof.line)
                or roi.properties.get(ID_KEY) != item.image_id):
            raise AssertionError(f'line ROI read back as {roi}')
        if read_line_roi(roi_path) != (tuple(prof.line), 3):
            raise AssertionError(f'line ROI reads back as {read_line_roi(roi_path)}')
        if imageid.roi_id(roi_path) != item.image_id:
            raise AssertionError('line ROI lost the image ID')
        overlay = np.asarray(Image.open(png_path))
        if overlay.shape[2] != 3 or overlay.shape[1] % planes.shape[-1]:
            raise AssertionError(f'overlay image {overlay.shape}')
        return f'{len(prof.distance)} samples over {prof.length:.1f} {prof.unit}'

    def cell_rois():
        from .cellroi import segment_cells
        planes = item.planes()
        rois = segment_cells(planes[1], planes[0], item.pixel_um)
        item.cells = rois
        rois.save(out / 'selftest_RoiSet.zip', properties=item.id_properties())
        return f'{len(rois)} cells'

    def cell_size_range():
        from .cellroi import RoiParams, segment_cells, size_range, threshold_cells
        yy, xx = np.mgrid[0:256, 0:256]
        bg = np.full((256, 256), 5, np.float32)
        nuc = np.zeros_like(bg)
        for cy, cx in ((128, 95), (128, 160)):  # two touching cells
            bg[(yy - cy) ** 2 + (xx - cx) ** 2 < 45 ** 2] = 60
            nuc[(yy - cy) ** 2 + (xx - cx) ** 2 < 14 ** 2] = 1000
        bg += np.random.default_rng(0).normal(0, 3, bg.shape).astype(np.float32)
        one = segment_cells(bg, None, 0.2)
        two = segment_cells(bg, None, 0.2, RoiParams(fit_size=True, min_cell_um2=120,
                                                     max_cell_um2=300))
        if len(one) != 1 or len(two) != 2:
            raise AssertionError(f'size fit: {len(one)} -> {len(two)} cells (want 1 -> 2)')
        a = [m['cell_area_um2'] for m in two.measurements()]
        if not all(120 <= x <= 300 for x in a):
            raise AssertionError(f'split cells outside the range: {a}')
        # manual mode: at or above the threshold is the ROI, nothing else
        man = threshold_cells(bg, nuc, 0.2, 30, 500, RoiParams(min_cell_um2=5))
        if len(man) != 1 or (man.labels > 0).sum() != ndi_fill(bg >= 30).sum():
            raise AssertionError('manual threshold ROI is not the area >= threshold')
        if not len(threshold_cells(bg, nuc, 0.2, 30, None, RoiParams(max_cell_um2=400))) == 0:
            raise AssertionError('manual mode ignored the maximum cell size')
        if size_range([100, 120, 130, 140, 150, 5000]) != (100.0, 150.0):
            raise AssertionError(f'size_range outlier: {size_range([100, 120, 130, 140, 150, 5000])}')
        from .cellroi import image_size_range
        if not np.allclose(image_size_range([1000]), (250.0, 3000.0)):
            raise AssertionError(f'image_size_range of one cell: {image_size_range([1000])}')
        # two cells joined by a thin neck, one nucleus missed: cut at the neck
        from .cellroi import CellRois, cut_necks
        yy, xx = np.mgrid[0:300, 0:400]
        two = (((yy - 150) ** 2 + (xx - 110) ** 2 < 75 ** 2) | ((yy - 150) ** 2 + (xx - 290) ** 2 < 75 ** 2)
               | ((abs(yy - 150) < 6) & (xx > 150) & (xx < 250)))
        one_nuc = (((yy - 150) ** 2 + (xx - 110) ** 2) < 30 ** 2).astype(np.int32)
        for nn in (one_nuc, None):
            cut = cut_necks(two.astype(np.int32), nn, two * 1.0, 0.2, RoiParams(neck_cut=True))
            sizes = sorted(np.bincount(cut.ravel())[1:].tolist())
            if len(sizes) != 2 or not 0.8 < sizes[0] / sizes[1] <= 1:
                raise AssertionError(f'neck cut {"with" if nn is not None else "without"} nucleus: {sizes}')
        if cut_necks(one_nuc, one_nuc, one_nuc * 1.0, 0.2, RoiParams(neck_cut=True)).max() != 1:
            raise AssertionError('neck cut split a round cell')
        # nucleus split: two touching round nuclei are two, a bean-shaped one stays one
        from .cellroi import segment_nuclei
        yy, xx = np.mgrid[0:200, 0:300]
        noise = np.random.default_rng(0).normal(0, 20, yy.shape)
        pair = ((yy - 100) ** 2 + (xx - 110) ** 2 < 45 ** 2) | ((yy - 100) ** 2 + (xx - 190) ** 2 < 45 ** 2)
        bean = ((((yy - 100) / 50.) ** 2 + ((xx - 150) / 80.) ** 2 < 1)
                & ~(((yy - 160) ** 2 + (xx - 150) ** 2) < 40 ** 2))
        for shape, want in ((pair, 2), (bean, 1)):
            got = segment_nuclei(shape * 1000.0 + noise, 0.2, RoiParams()).max()
            if got != want:
                raise AssertionError(f'nucleus split: {got} nuclei, expected {want}')
        # a dim nucleus next to bright ones is found (its own LUT and threshold)
        from scipy import ndimage as _ndi
        img = np.zeros((200, 300))
        for cy, cx, v in ((60, 60, 1000), (60, 150, 1000), (140, 100, 900), (130, 230, 250)):
            img[(yy - cy) ** 2 + (xx - cx) ** 2 < 30 ** 2] = v
        img = _ndi.gaussian_filter(img, 2) + noise
        got = segment_nuclei(img, 0.2, RoiParams()).max()
        if got != 4:
            raise AssertionError(f'dim nucleus: {got} nuclei, expected 4')
        # nucleus re-detected inside fixed cell ROIs: one nucleus per cell, each
        # cell its own threshold (a dim and a bright nucleus), the cells unchanged
        yy, xx = np.mgrid[0:200, 0:400]
        cells = np.zeros(yy.shape, np.int32)
        cells[20:180, 10:190] = 1
        cells[20:180, 210:390] = 2
        sig = np.full(yy.shape, 100.0)
        sig[(yy - 100) ** 2 + (xx - 100) ** 2 < 35 ** 2] = 2000   # bright
        sig[(yy - 100) ** 2 + (xx - 300) ** 2 < 35 ** 2] = 300    # dim
        sig[(yy - 100) ** 2 + (xx - 150) ** 2 < 4 ** 2] = 2000    # speck, not a second nucleus
        sig = _ndi.gaussian_filter(sig, 1.5) + np.random.default_rng(1).normal(0, 10, yy.shape)
        cr = CellRois(cells.copy(), None, 0.2)
        found = cr.redetect_nuclei(sig)
        disc = np.pi * 35 ** 2
        for l in (1, 2):
            n = cr.nuclei == l
            from skimage.measure import label as _lab
            if not found[l] or _lab(n).max() != 1 or not 0.8 < n.sum() / disc < 1.2:
                raise AssertionError(f'cell nucleus {l}: found {found[l]}, {_lab(n).max()} pieces, '
                                     f'{n.sum() / disc:.2f} of the disc')
        if not np.array_equal(cr.labels, cells) or not cr.nuc_thr[1][0] > cr.nuc_thr[2][0]:
            raise AssertionError(f'cell nucleus: cells changed or thresholds {cr.nuc_thr}')
        cr.redetect_nuclei(sig, [2], {2: 1e6})  # manual threshold above the signal: no nucleus
        if (cr.nuclei == 2).any() or cr.nuc_thr[2] != (1e6, False):
            raise AssertionError('manual per-cell nucleus threshold not used')
        cr.undo()
        if not (cr.nuclei == 2).any():
            raise AssertionError('nucleus re-detection not undone')
        empty = CellRois(cells.copy(), None, 0.2)
        if any(empty.redetect_nuclei(np.where(cells == 2, 100.0, sig)
                                     + np.random.default_rng(2).normal(0, 10, yy.shape), [2]).values()):
            raise AssertionError('noise in a cell without a nucleus taken as its nucleus')
        # manual cut line
        yy, xx = np.mgrid[0:300, 0:400]
        cr = CellRois(two.astype(np.int32), one_nuc.copy(), 0.2)
        new = cr.cut([(200, 120), (200, 180)])
        if len(new) != 1 or len(cr) != 2 or (cr.nuclei == 1).sum() != (one_nuc > 0).sum():
            raise AssertionError(f'manual cut: new {new}, cells {len(cr)}')
        if (cr.labels > 0).sum() != two.sum():
            raise AssertionError('manual cut lost pixels')
        cr.undo()
        if len(cr) != 1:
            raise AssertionError('manual cut not undone')
        return (f'touching cells 1 -> 2 ({a[0]:.0f}, {a[1]:.0f} µm²), manual threshold ROI, '
                'neck cut, manual cut line, nucleus split by shape, dim nucleus, '
                'nucleus per cell (own threshold)')

    def coloc2():
        from .coloc import Coloc2Settings, ValueType, run_coloc2
        from .coloc_panel import ColocRecord, region_mask, save_pdf_report, write_coloc_csv
        planes = item.planes()
        cells = item.cells
        recs = []
        for l in cells.ids():
            for key in ('cell', 'cyto'):
                m = region_mask(cells, l, key)
                res = run_coloc2(planes[0], planes[1], m,
                                 Coloc2Settings(costes_randomisations=5, display_images=True),
                                 ValueType.for_dtype('uint16'), ('DAPI', 'GFP'), f'{key}{l:03d}')
                recs.append(ColocRecord(item.label, item.image_id, item.source_name, 0, 'MIP',
                                        f'{key}{l:03d}', key, l, 'DAPI', 'GFP', int(m.sum()), res))
        r = recs[0].result
        names = [n for n, _, _ in r.values]
        for need in ("Pearson's R value (no threshold)", "Manders' tM1 (Above autothreshold of Ch2)",
                     "Kendall's Tau-b rank correlation value", 'Costes P-Value'):
            if need not in names:
                raise AssertionError(f'missing {need}')
        if len(r.histograms) != 3:
            raise AssertionError(f'{len(r.histograms)} histograms')
        n = write_coloc_csv(out / 'selftest_coloc2.csv', recs)
        save_pdf_report(out / 'selftest_coloc2.pdf', recs[0])
        item.coloc = recs
        return f'{n} ROIs, cell001 r = {r.value("Pearson\'s R value (no threshold)"):.3f}'

    def intensity():
        from .intensity import (ParticleSettings, detect_particles, is_particle_file,
                                contour_particles, is_contour_file, load_particles, make_regions, measure_cells,
                                measure_particles, save_particle_sets, save_particles, write_rows)
        planes = item.planes()
        cells = item.cells
        # two bright spots in every cytosol of the GFP channel
        img = planes.copy()
        yy, xx = np.mgrid[:img.shape[1], :img.shape[2]]
        for l in cells.ids():
            cx, cy = cells.centroid(l)
            for dx in (-30, 30):
                img[1][(yy - cy) ** 2 + (xx - cx - dx) ** 2 < 16] = 900
        s = ParticleSettings('GFP', 1, 'cyto', 'otsu', 0, 5)
        p = detect_particles(cells, img[1], s, 16)
        counts = p.counts(cells)
        if any(counts.get(l) != 2 for l in cells.ids()):
            raise AssertionError(f'particles per cell: {counts}')
        regions = make_regions(['cell', 'nuc', 'cyto', 'particle'], ['cyto - particle'])
        rows = measure_cells(img, cells, regions, item.channels, item.pixel_um, p,
                             stats=('Mean', 'RawIntDen'))
        by = {(r['roi'], r['region']): r for r in rows}
        for l in cells.ids():
            k = f'cell{l:03d}'
            if by[k, 'particle']['GFP_Mean'] != 900:
                raise AssertionError(f'{k} particle mean {by[k, "particle"]["GFP_Mean"]}')
            if by[k, 'particle']['area_px'] + by[k, 'cyto - particle']['area_px'] \
                    != by[k, 'cytosol']['area_px']:
                raise AssertionError(f'{k}: particle + rest != cytosol')
            cell = cells.labels == l
            if not np.isclose(by[k, 'cell']['DAPI_Mean'], img[0][cell].mean(), rtol=1e-6):
                raise AssertionError(f'{k} cell mean')
        write_rows(out / 'selftest_intensity.csv', rows)
        # one row per particle: round discs 60 px apart, partition = particle / rest
        prow = measure_particles(img, cells, p, item.channels, item.pixel_um, stats=('Mean',))
        if len(prow) != 2 * len(cells.ids()):
            raise AssertionError(f'per-particle rows {len(prow)}')
        unit = 'um' if item.pixel_um else 'px'
        cal = item.pixel_um or 1.0
        for r in prow:
            if not (r['circularity'] > 0.85 and r['solidity'] > 0.85 and r['aspect_ratio'] < 1.15):
                raise AssertionError(f'disc shape {r}')
            if abs(r[f'nnd_{unit}'] - 60 * cal) > 0.5 * cal:
                raise AssertionError(f'nearest neighbour {r[f"nnd_{unit}"]}')
            rest = by[r['roi'], 'cyto - particle']['GFP_Mean']
            if not np.isclose(r['GFP_partition'], 900 / rest, rtol=1e-5):
                raise AssertionError(f'partition {r["GFP_partition"]} vs {900 / rest}')
        write_rows(out / 'selftest_particle_shape.csv', prow)
        zp = save_particles(out / 'selftest_particles.zip', cells, p, item.id_properties())
        back, s2 = load_particles(zp, cells.shape)
        if (back.mask ^ p.mask).any() or s2 != s or not is_particle_file(zp):
            raise AssertionError('particle ROI round trip')
        if len(type(cells).load(zp, cells.shape)) != 0:
            raise AssertionError('particle ROIs read as cells')
        # automatic spot detection: a touching pair and a dim spot per cytosol
        img = planes[1].astype(np.float32).copy()
        spots = []
        for l in cells.ids():
            cx, cy = cells.centroid(l)
            spots += [(cx - 30, cy, 400), (cx - 30, cy + 4, 400), (cx + 30, cy, 60)]
        for x, y, a in spots:
            img += a * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * 1.5 ** 2))
        sa = ParticleSettings('GFP', 1, 'cyto', 'spot', min_px=3, k=4.0)
        pa = detect_particles(cells, img, sa, 16, item.pixel_um)
        ca = pa.counts(cells)
        if any(ca.get(l) != 3 for l in cells.ids()):
            raise AssertionError(f'auto particles per cell: {ca}')
        comp = pa.components(cells)
        hit = {int(comp[int(round(y)), int(round(x))]) for x, y, _ in spots}
        if 0 in hit or len(hit) != len(spots):
            raise AssertionError('auto particles miss or merge spots')
        zp = save_particles(out / 'selftest_particles_auto.zip', cells, pa)
        back, s3 = load_particles(zp, cells.shape)
        if s3 != sa or back.counts(cells) != ca or (back.mask ^ pa.mask).any():
            raise AssertionError('auto particle ROI round trip')
        # shape from sub-pixel iso-intensity outlines (half max), intensity from pixels
        crow = measure_particles(img[None], cells, pa, ['GFP'], item.pixel_um,
                                 contour_plane=img, contour_level=0.5)
        prow = {r['particle']: r for r in measure_particles(img[None], cells, pa, ['GFP'],
                                                            item.pixel_um)}
        for r in crow:
            if r['shape_outline'] != 'iso-contour 0.5' or r['GFP_Mean'] != prow[r['particle']]['GFP_Mean']:
                raise AssertionError(f'contour row {r}')
        lone = [r for r in crow if r['GFP_Mean'] < 150]  # the dim round spots, alone
        if len(lone) != len(cells.ids()) or any(r['circularity'] < 0.92 or r['solidity'] < 0.98
                                                for r in lone):
            raise AssertionError(f'iso-contour shape of round spots {lone}')
        # intensities inside the iso-contours: fewer pixels, brighter mean, same particles
        irow = measure_particles(img[None], cells, pa, ['GFP'], item.pixel_um,
                                 contour_plane=img, contour_level=0.5, intensity_level=0.5)
        for r in irow:
            q = prow[r['particle']]
            if r['intensity_roi'] != 'iso-contour 0.5' or not 0 < r['area_px'] <= q['area_px'] \
                    or r['GFP_Mean'] < q['GFP_Mean'] - 1e-6:
                raise AssertionError(f'contour intensity {r} vs {q}')
        cp = contour_particles(img, cells, pa, 0.5)
        if cp.counts(cells) != ca or (cp.mask & ~pa.mask).sum() > pa.mask.sum() // 2:
            raise AssertionError('contour particles')
        files = save_particle_sets(out / 'selftest_particles_iso.zip', cells, pa, None, img, 0.5)
        if len(files) != 2 or not is_contour_file(files[1]) or is_particle_file(files[1]) \
                or not is_particle_file(files[0]):
            raise AssertionError(f'contour ROI files {files}')
        return f'{len(rows)} rows, {sum(counts.values())} particles, auto {sum(ca.values())}'

    def image_id_pairing():
        from .app import load_items
        from .imageid import plan_pairing, roi_id, tiff_id
        from .crops import is_crop_file, load_crop_rois
        crop_zips = [Path(f) for f in export_item_files if f.endswith('_crops.zip')]
        if len(crop_zips) != 1 or not is_crop_file(crop_zips[0]) \
                or load_crop_rois(crop_zips[0]) != item.crops:
            raise AssertionError(f'crop ROI file: {crop_zips}')
        files = [Path(f) for f in export_item_files if f.endswith('.tif')]
        ids = {tiff_id(f)[0] for f in files} | {roi_id(out / 'selftest_RoiSet.zip')} \
            | {roi_id(crop_zips[0])}
        if ids != {item.image_id}:
            raise AssertionError(f'IDs in exports: {ids}')
        plan = plan_pairing(files + [out / 'selftest_RoiSet.zip'])
        best = plan['exports'][item.image_id][0]
        back = load_items(best)[0]
        if back.image_id != item.image_id or back.image.shape != item.image.shape:
            raise AssertionError(f'reloaded {best.name}: {back.image_id}')
        return f'{item.image_id} in {len(files)} TIFFs + RoiSet, reopened {best.name}'

    def same_name_export():
        from dataclasses import replace

        from .lut import export_all, export_item, item_folder
        twin = _synthetic_item()
        twin.image = replace(twin.image, metadata={'image_id': 'SELF-TEST-0002'})
        folders = {item_folder(it) for it in (item, twin)}
        if len(folders) != 2:
            raise AssertionError(f'per-image folders collide: {folders}')
        for it in (item, twin):
            export_item(it, out / 'same_name' / item_folder(it), crops=False, raw_stack=False)
        flat = export_all([item, twin], out / 'same_name_flat', crops=False, raw_stack=False)
        if len(set(flat)) != 2:
            raise AssertionError(f'flat export overwrote: {flat}')
        return ', '.join(sorted(folders))

    def figure():
        from .figure import FigureSpec, fill_row_by_channels, save_figure
        spec = FigureSpec()
        fill_row_by_channels(spec, 0, item)
        for ext in ('png', 'pdf', 'svg', 'tif'):
            save_figure(spec, out / f'selftest_figure.{ext}', dpi=100)

    def lazy_tcf():
        import time

        from .io import read_image
        path = out / 'selftest.TCF'
        _synthetic_tcf(path)
        image = read_image(path, aligned=True)
        if image.volume_loaded or image.shape != (3, 12, 60, 64):
            raise AssertionError(f'expected a lazy (3, 12, 60, 64) image: {image.shape}')
        t0 = time.perf_counter()
        planes = {z: image.plane(z) for z in ('mip', 0, 5, 11)}
        dt = time.perf_counter() - t0
        if image.volume_loaded:
            raise AssertionError('reading planes loaded the whole volume')
        vol = image.data
        for z, p in planes.items():
            ref = vol.max(axis=1) if z == 'mip' else vol[:, z]
            if not np.allclose(p, ref):
                raise AssertionError(f'plane {z} differs from the volume')
        image.load_time(1)
        if image.volume_loaded or image.t != 1:
            raise AssertionError('changing T kept the old volume')
        if not np.allclose(image.plane(5), image.data[:, 5]):
            raise AssertionError('plane at t=1 differs from the volume')
        return f'4 planes in {dt * 1000:.0f} ms, planes == volume at t 0 and 1'

    def read_ahead():
        import time

        from scipy import ndimage as ndi

        from .io import _FlMapper
        from .lut import ImageItem
        from .io import Image
        from .prefetch import TimeCache, plane_at, preview_at, reads_ahead
        # the fast FL resampling gives ndimage's pixels
        hg = {'nx': 64, 'ny': 60, 'nz': 12, 'rx': 0.2, 'ry': 0.2, 'rz': 0.5}
        fg = {'nx': 48, 'ny': 45, 'nz': 5, 'rx': 0.2667, 'ry': 0.2667, 'rz': 0.6}
        m = _FlMapper(hg, fg, 0.5, shift_px=(0.3, -0.7))
        src = np.random.default_rng(3).random((45, 48)).astype(np.float32)
        ref = ndi.affine_transform(src, [m.sy, m.sx], offset=[m.oy, m.ox],
                                   output_shape=m.shape, order=1)
        if not np.allclose(m.xy(src), ref, atol=1e-5):
            raise AssertionError('fast FL resampling differs from ndimage')
        path = out / 'selftest_t4.TCF'
        _synthetic_tcf(path, nt=4)
        item = ImageItem.load(path, aligned=True)
        item.z = 5
        tc = TimeCache()
        item.time_cache = tc
        if not reads_ahead(item):
            raise AssertionError('a Z+T image is not read ahead')
        # Z-stack time series: every timepoint of the current Z is read ahead
        t0 = time.perf_counter()
        tc.follow(item)
        while tc.cached(item, exact=True) < item.nt:
            if time.perf_counter() - t0 > 30:
                raise AssertionError(f'read ahead {tc.cached(item, exact=True)}/{item.nt}')
            time.sleep(0.01)
        dt = time.perf_counter() - t0
        for t in range(item.nt):
            if not np.array_equal(tc.get(item, t), plane_at(item.image, t, 5)):
                raise AssertionError(f'read-ahead plane at t={t} differs')
        item.set_t(3)
        if not np.allclose(item.planes(), item.image.data[:, 5], atol=1e-3):
            raise AssertionError('read-ahead plane differs from the volume')
        # MIP while dragging: a quick approximate plane, the exact one on release
        prev, ok = preview_at(item.image, 2, 'mip')
        exact = item.image.plane_loader(2, 'mip')
        if ok or prev.shape != exact.shape or not np.array_equal(prev[0], exact[0]):
            raise AssertionError('MIP preview: flagged exact, wrong shape or RI channel')
        item.z = 'mip'
        item.set_t(2)
        item.show_planes(prev, ok)
        item.drop_preview()
        if not np.array_equal(item.planes(), exact):
            raise AssertionError('exact MIP not restored after the preview')
        tc.follow(None)
        # single-plane time series: no read-ahead, only the last few planes
        rng = np.random.default_rng(4)
        frames = rng.random((6, 2, 1, 30, 40)).astype(np.float32)
        flat = ImageItem(path=Path('selftest_t2d.tif'), label='t2d', image=Image(
            frames[0], ['A', 'B'], {'Z': None, 'Y': 0.2, 'X': 0.2},
            times=[10.0 * i for i in range(6)], loader=lambda t: frames[t]))
        flat.reset_luts()
        if reads_ahead(flat):
            raise AssertionError('a single-plane time series is read ahead')
        tc.follow(flat)
        for t in range(6):
            tc.follow(flat, t)
            while tc.get(flat, t) is None:
                if time.perf_counter() - t0 > 30:
                    raise AssertionError(f'background load of t={t} did not finish')
                time.sleep(0.01)
            if not np.array_equal(tc.get(flat, t), frames[t][:, 0]):
                raise AssertionError(f'background plane at t={t} differs')
        if tc.cached(flat) > tc.keep:
            raise AssertionError(f'kept {tc.cached(flat)} planes, limit {tc.keep}')
        tc.follow(None)
        return f'{item.nt} Z+T timepoints read ahead in {dt * 1000:.0f} ms; 2D+T keeps {tc.keep}'

    def projections():
        from .io import Image
        from .lut import ImageItem
        from .stack import StackView, export_projection, export_rotation, project_2d, project_3d
        rng = np.random.default_rng(2)
        vol = rng.random((2, 8, 40, 50)).astype(np.float32) * 100
        image = Image(vol, ['A', 'B'], {'Z': 0.6, 'Y': 0.2, 'X': 0.2},
                      colors=[(1.0, 0.0, 0.0), (0.0, 1.0, 0.0)])
        it = ImageItem(path=Path('selftest_stack.tif'), image=image, label='stack')
        it.reset_luts()
        p0 = project_3d(vol, 0, 'Y', 3.0)
        off = [o for o in range(p0.shape[2] - 49) if np.array_equal(p0[:, :, o:o + 50],
                                                                     project_2d(vol))]
        if not off:
            raise AssertionError('3D projection at 0 degrees != 2D max projection')
        view = StackView(it)
        view.settings.method_2d = 'sum'
        view.compute()
        view.sync()
        if not np.isclose(view.luts[0].vmax, it.luts[0].vmax * 8):
            raise AssertionError('sum projection LUT not scaled by the slice count')
        view.settings.mode, view.settings.angle = '3d', 30
        res = view.compute()
        built = view.raw3d_key
        view.settings.angle = 60
        view.preview_rgb()
        if view.raw3d_key != built:
            raise AssertionError('turning the 3D view rebuilt its structure')
        view.luts[0].vmax *= 0.5
        if not view.lut_stale():
            raise AssertionError('LUT change not flagged for 3D refresh')
        view.refresh_3d()
        if view.lut_stale():
            raise AssertionError('3D refresh did not apply the LUT')
        files = export_projection(view, out / 'stack' / 'selftest_3d')
        files += export_rotation(view, out / 'stack' / 'selftest_rot', range(0, 90, 30))
        files += export_rotation(view, out / 'stack' / 'selftest_rot', range(0, 90, 30),
                                 movie_fps=5)
        if not files[-1].endswith('.mp4'):
            raise AssertionError(f'rotation MP4: {files[-1]}')
        return f'3D {res.shape}, {len(files)} files'

    def window():
        import time

        from PySide6.QtWidgets import QApplication

        from .app import MainWindow
        from .figure_window import FigureWindow  # noqa: F401
        app = QApplication.instance() or QApplication([sys.argv[0]])
        from . import theme
        theme.apply(app)
        win = MainWindow()
        win.show()
        app.processEvents()
        tabs = [win.right_tabs.tabText(i) for i in range(win.right_tabs.count())]
        if tabs != ['LUT', '마커', '이미지 정보']:
            raise AssertionError(f'tabs at start: {tabs}')
        # side panes keep their widths: a wider window only widens the preview
        # (start wide enough that the preview is above its minimum width)
        win.resize(1500, 800)
        app.processEvents()
        before = win.main_split.sizes()
        win.resize(1800, 800)
        app.processEvents()
        after = win.main_split.sizes()
        if after[0] != before[0] or after[2] != before[2] or after[1] <= before[1]:
            raise AssertionError(f'pane widths on resize: {before} -> {after}')
        # long image names wrap in the list instead of being cut
        import types

        from .image_tree import ImageTree
        tree = ImageTree()
        tree.resize(200, 300)
        tree.rebuild([types.SimpleNamespace(label='short', group=''),
                      types.SimpleNamespace(label='260911.082423.260911.001.PRD+antiRTN4.A1.TP01_very_long',
                                            group='')])
        tree.show()
        app.processEvents()
        h1, h2 = (tree.visualItemRect(tree.item(r)).height() for r in (0, 1))
        tree.close()
        if h2 < 2 * h1 - 8:
            raise AssertionError(f'long name not wrapped: row heights {h1}, {h2}')
        # Coloc 2 options flow onto more lines in a narrow pane
        from .flow import FlowLayout
        if not win.coloc_panel.findChildren(FlowLayout):
            raise AssertionError('Coloc 2 options not in a flow layout')
        win.add_files([out / 'selftest.TCF'])
        win.add_files([out / 'selftest.TCF'], explicit=True)
        if len(win.items) != 1:
            raise AssertionError('불러오기 opened an image that is already in the list')
        if win.info_panel.summary is None or win.info_panel.gen.rowCount() == 0:
            raise AssertionError('image info tab empty')
        # dragging T draws read-ahead timepoints; releasing settles on the last one
        win.t_slider.setSliderDown(True)
        win.t_slider.setValue(1)
        t0 = time.perf_counter()
        while win.current.t != 1 and time.perf_counter() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        win.t_slider.setSliderDown(False)
        win.t_slider.sliderReleased.emit()
        app.processEvents()
        if win.current.t != 1:
            raise AssertionError('dragging the T slider did not show t=2')
        if win.current._planes_preview or not np.array_equal(
                win.current.planes(), win.current.image.plane_loader(1, win.current.z)):
            raise AssertionError('releasing the T slider kept the preview plane')
        # right-drag on the image: left/right = T, up/down = Z, drawn while moving
        it = win.current
        if not win._can_scrub():
            raise AssertionError('right-drag through T/Z not offered for a Z+T image')
        win.canvas.scrubStarted.emit()
        win.canvas.scrubDragged.emit(-win.canvas.viewport().width(), -40.0)
        t0 = time.perf_counter()
        while win._t_want is not None and time.perf_counter() - t0 < 30:
            app.processEvents()
            time.sleep(0.01)
        win.canvas.scrubEnded.emit()
        app.processEvents()
        if it.t != 0 or it.z in ('mip', 'mid') or it.z <= it.nz // 2:
            raise AssertionError(f'right-drag ended at t={it.t}, z={it.z}')
        if win.t_slider.value() != 0 or win.z_slider.value() != it.z + 1:
            raise AssertionError('right-drag did not move the T / Z sliders')
        if it._planes_preview or not np.allclose(
                it.planes(), it.image.plane_loader(0, it.z), atol=1e-3):
            raise AssertionError('right-drag left a wrong plane')
        win.z_slider.setValue(4)
        win._z_changed()
        # v0.73 canvas view icons: [라인 프로파일 · 단면 · 3D 투영], one at a time
        if 'stack_tab' in win.tab_pages or 'profile_tab' in win.tab_pages:
            raise AssertionError('스택 / 라인 프로파일 tabs still there')
        if win.view_btns['3d'].parentWidget() is not win.view_btns['line'].parentWidget():
            raise AssertionError('view icons not on one capsule')
        win.view_btns['3d'].setChecked(True)
        app.processEvents()
        pane = win.view3d_pane
        if win.view_mode != '3d' or win.view_stack.currentWidget() is not pane or not win._stack_on():
            raise AssertionError('3D icon did not switch the canvas to the 3D view')
        pane.wait(120)
        cache = pane.cache(win.current)
        if cache.done != win.current.nt or any(cache.get(t) is None for t in range(win.current.nt)):
            raise AssertionError(f'3D: not every timepoint prepared ({cache.done}/{win.current.nt})')
        if cache.frame_shape() is None or cache.frame_shape()[1] < 2:
            raise AssertionError('3D volume without depth')
        chip0 = pane.right.text()
        pane.view.ball.drag(40, 25)
        pane.view.turned.emit()
        img3d = pane.view.render_now()
        if img3d is None or img3d.max() <= 0 or pane.right.text() == chip0:
            raise AssertionError('3D: render / angle chip')
        if '완료' not in pane.status.text() and '준비 완료' not in pane.status.text():
            raise AssertionError(f'3D chip: {pane.status.text()}')
        win.view_btns['sect'].setChecked(True)  # exclusive: 3D goes off
        app.processEvents()
        sv = win.section_pane.view
        if win.view_btns['3d'].isChecked() or win.view_mode != 'sect' or sv.stack is None:
            raise AssertionError('section icon: not exclusive / no stack')
        sv.set_point(7, 9)
        xy, xz, yz = sv.planes()
        st0 = np.asarray(win.current.image.data)
        if not (np.array_equal(xz, st0[:, :, 9, :]) and np.array_equal(yz[:, :, 0], st0[:, 0, :, 7])):
            raise AssertionError('sections are not the cuts at the clicked point')
        sv.zPicked.emit(1)
        app.processEvents()
        win._z_changed()
        if win.current.z != 1 or sv.z() != 1:
            raise AssertionError(f'clicking a section did not move Z ({win.current.z})')
        # MIP check box: the XY panel = max over Z, the sections stay the cuts (v0.74)
        win.section_pane.mip_check.setChecked(True)
        app.processEvents()
        xy_m, xz_m, _yz_m = sv.planes()
        if not np.array_equal(xy_m, st0.max(axis=1)) or not np.array_equal(xz_m, st0[:, :, 9, :]):
            raise AssertionError('section MIP: XY not the MIP or the section changed')
        win.section_pane.mip_check.setChecked(False)
        # a scale bar per panel, sized to the panel
        g = sv.geometry_rects()
        per = (sv.pixel_um() or 0) / g[3]
        bars = [sv.bar_length(r, per, 30) for r in g[:3]] if per else []
        if not bars or any(b is None or b[1] > r.width() / 3 + 1e-6 for b, r in zip(bars, g[:3])):
            raise AssertionError(f'section scale bars: {bars}')
        sv.grab()
        win.view_btns['sect'].setChecked(False)  # pressing it again: back to XY
        app.processEvents()
        if win.view_mode or win.view_stack.currentWidget() is not win.canvas:
            raise AssertionError('view icon off did not return to XY')
        if win.current.image.volume_loaded:
            raise AssertionError('volume kept after leaving the section / 3D view')
        win.z_slider.setValue(4)
        win._z_changed()
        # crop regions: drag one to move it (kept inside the image, same size)
        h, w = win.current.image.shape[-2:]
        win._crop_drawn(2, 2, 12, 10)
        win.canvas.cropMoved.emit(0, 5, 3)
        if win.current.crops[0] != (7, 5, 17, 13):
            raise AssertionError(f'crop move: {win.current.crops[0]}')
        win.canvas.cropMoved.emit(0, 10 * w, -10 * h)
        if win.current.crops[0] != (w - 10, 0, w, 8):
            raise AssertionError(f'crop move not clamped: {win.current.crops[0]}')
        # v0.58: no Crop tab; the Crop icon on the canvas shows / draws the
        # regions and stays on; each region is a row under its image
        if 'crop_tab' in win.tab_pages:
            raise AssertionError('Crop tab still there')
        if win.crop_btn.parentWidget() is not win.zoom_btn.parentWidget():
            raise AssertionError('Crop icon is not on the canvas toolbar')
        from .image_tree import CROP
        row = win.items.index(win.current)
        leaf = win.file_list.item(row)
        kids = [leaf.child(i) for i in range(leaf.childCount())]
        if len(kids) != len(win.current.crops) or any(c.data(0, CROP) != k for k, c in enumerate(kids)):
            raise AssertionError('crop rows under the image')
        win.crop_btn.setChecked(False)
        win.update_preview()
        if win.canvas._crops:
            raise AssertionError('crop regions drawn while the Crop icon is off')
        win.crop_btn.setChecked(True)
        win.update_preview()
        if win.canvas._crops != win.current.crops or not win.canvas.crop_mode:
            raise AssertionError('Crop icon on: regions not shown / not drawing')
        win._crop_drawn(20, 20, 30, 30)
        if not win.crop_btn.isChecked() or leaf.childCount() != len(win.current.crops):
            raise AssertionError('drawing a crop switched the icon off / no row')
        win.file_list.setCurrentItem(leaf.child(0))
        if win._selected_crop() != 0 or win.file_list.currentRow() != row:
            raise AssertionError('crop row did not select the crop')
        m = win.list_menu(leaf.child(0))
        if not any('Crop 삭제' in a.text() for a in m.actions()):
            raise AssertionError('crop row context menu')
        win.delete_crop()
        if leaf.childCount() != len(win.current.crops):
            raise AssertionError('crop row not removed')
        win.crop_btn.setChecked(False)
        win.file_list.setCurrentRow(row)
        win.clear_crops()
        # rectangle zoom
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        win.canvas.fit()
        before = win.canvas.transform().m11()
        win.zoom_btn.setChecked(True)
        vp = win.canvas.viewport()
        c = vp.rect().center()
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, c)
        QTest.mouseMove(vp, c + QPoint(20, 20))
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           c + QPoint(20, 20))
        if win.zoom_btn.isChecked() or win.canvas.transform().m11() <= before * 2:
            raise AssertionError('rectangle zoom')
        win.canvas.fit()
        win.line_btn.setChecked(True)
        app.processEvents()
        if win.view_mode != 'line' or not win.canvas.line_mode:
            raise AssertionError('line profile icon did not turn line drawing on')
        win.canvas.lineDrawn.emit(5.0, 5.0, 50.0, 40.0)
        win.profile_panel.width.setValue(3)
        win.profile_panel.refresh()
        prof = win.profile_panel.profile
        if prof is None or prof.values.shape[0] != len(win.current.channels):
            raise AssertionError('no profile after drawing a line')
        if not win.canvas._line_items:
            raise AssertionError('profile line not drawn on the canvas')
        win.live_box.refresh()
        if win.live_box.plots.currentWidget() is not win.profile_panel.plot \
                or not win.profile_strip.isVisibleTo(win.live_box):
            raise AssertionError('line profile plot / 내보내기 not under the canvas')
        # legend beside the plot instead of the number tiles (v0.74), none inside
        lb = win.live_box
        if not lb.legend.isVisibleTo(lb) or lb.grid_w.isVisibleTo(lb) \
                or len(lb.legend.entries) == 0 or win.profile_panel.ax.get_legend() is not None:
            raise AssertionError('line profile legend not beside the plot')
        # 자 (ruler): a temporary line with 1 µm ticks, gone when the icon is off
        from . import ruler
        win.view_btns['ruler'].setChecked(True)
        app.processEvents()
        if win.view_mode != 'ruler' or not win.canvas.ruler_mode or win.line_btn.isChecked():
            raise AssertionError('ruler icon')
        if not win.view_mode_actions['ruler'].isChecked() or win.view_mode_actions['line'].isChecked():
            raise AssertionError('View › 자 not in step with the icon')
        win.canvas.show_ruler((2.0, 3.0, 40.0, 3.0))
        um = win.current.pixel_um
        tk = ruler.ticks(win.canvas.ruler_line(), um)
        if not um or len(tk) != int(38 * um) + 1 or not ruler.label(win.canvas.ruler_line(), um).endswith('µm'):
            raise AssertionError(f'ruler ticks / label: {len(tk)}')
        win.canvas.grab()
        win.view_btns['ruler'].setChecked(False)
        app.processEvents()
        if win.canvas.ruler_line() is not None or win.view_mode:
            raise AssertionError('ruler kept after the icon went off')
        win.view_mode_actions['sect'].setChecked(True)  # the View command turns the icon on
        app.processEvents()
        if win.view_mode != 'sect' or not win.view_btns['sect'].isChecked():
            raise AssertionError('View › 단면 보기')
        win.view_mode_actions['sect'].setChecked(False)
        app.processEvents()
        win.coloc_panel.whole.setChecked(True)
        win.coloc_panel.nrand.setValue(3)
        win.coloc_panel._run([win.current])
        win.coloc_panel.bind(win.current)
        if not win.current.coloc or win.coloc_panel.table.rowCount() != len(win.current.coloc):
            raise AssertionError('Coloc 2 tab produced no results')
        win.coloc_panel._draw()
        # its 2D histogram opens in the graph editor as a heat map
        gw = win.open_graph('coloc')
        if gw is None or gw.spec.chart != 'heatmap' or gw.art.get('ax') is None:
            raise AssertionError('Coloc 2 graph editor')
        gw.close()
        # zoom: Cmd/Ctrl + drag up zooms in around the press point, [ ] step
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent
        win.canvas.fit()
        s0 = win.canvas.transform().m11()
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, c)
        QTest.mouseMove(vp, c - QPoint(0, 120))
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
                           c - QPoint(0, 120))
        s1 = win.canvas.transform().m11()
        if not s1 > s0 * 1.2:
            raise AssertionError(f'Cmd+drag zoom: {s0:.3f} -> {s1:.3f}')
        win.canvas.zoom_by(1 / 1.25)
        if abs(win.canvas.transform().m11() - s1 / 1.25) > 1e-6:
            raise AssertionError('[ zoom out')
        # the plain wheel moves through time (one step per notch), not the zoom
        t_before, s2 = win.current.t, win.canvas.transform().m11()

        def wheel(dy):
            ev = QWheelEvent(QPointF(c), QPointF(vp.mapToGlobal(c)), QPoint(0, 0), QPoint(0, dy),
                             Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                             Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(vp, ev)
            app.processEvents()

        wheel(-120)
        if win.current.t != min(t_before + 1, win.current.nt - 1) \
                or win.canvas.transform().m11() != s2:
            raise AssertionError(f'wheel: t {t_before} -> {win.current.t}')
        wheel(120)
        if win.current.t != t_before:
            raise AssertionError('wheel back')
        # feature-menu tabs: open next to LUT / 이미지 정보 in menu order, close again
        win.set_view_mode('')
        win.tool_actions['roi_tab'].setChecked(True)
        win.tool_actions['coloc_tab'].setChecked(True)
        tabs = [win.right_tabs.tabText(i) for i in range(win.right_tabs.count())]
        if tabs[:4] != ['LUT', '마커', '이미지 정보', '세포질 ROI'] or 'Coloc 2' not in tabs \
                or '라인 프로파일' in tabs or not win.tab_current('coloc_tab'):
            raise AssertionError(f'menu tabs: {tabs}')
        win.tool_actions['coloc_tab'].setChecked(False)
        if win.tab_open('coloc_tab'):
            raise AssertionError('menu did not close the tab')
        # Tool next to 파일 holds one submenu per feature; the markers sit fixed in the LUT tab
        menus = [a.text() for a in win.menuBar().actions()]
        tools = [a.text() for a in win.tool_menu.actions() if a.menu()]
        groups = {a.text(): [b.text() for b in a.menu().actions() if b.menu()]
                  for a in win.tool_menu.actions() if a.menu()}
        want = {'검출': ['세포질 ROI', '입자 ROI', 'mitoROI'], '추적': ['입자 추적', '세포질 강도 추적'],
                '측정': ['등거리 띠', 'Coloc 2', 'FRAP 측정', '미토 형태 (MiNA)']}
        if menus != ['파일', 'Tool', 'View', '그래프', 'Figure'] or tools != list(want) \
                or groups != want or 'marker_tab' in win.tab_pages:
            raise AssertionError(f'menus: {menus} / Tool: {groups}')
        measure_menu = next(a.menu() for a in win.tool_menu.actions() if a.text() == '측정')
        frap_items = [a.text() for a in next(a.menu() for a in measure_menu.actions()
                                             if a.text() == 'FRAP 측정').actions()]
        if 'FRAP ROI 불러오기…' not in frap_items or 'FRAP 측정 탭 열기' not in frap_items:
            raise AssertionError(f'Tool › FRAP 측정: {frap_items}')
        # View opens / closes each feature tab, in step with Tool › … 탭 열기 and the tab's ×
        win.view_actions['frap_tab'].setChecked(True)
        if not win.tab_open('frap_tab') or not win.tool_actions['frap_tab'].isChecked():
            raise AssertionError('View did not open the FRAP tab')
        win.hide_tab('frap_tab')
        if win.view_actions['frap_tab'].isChecked() or win.tool_actions['frap_tab'].isChecked():
            raise AssertionError('View item still ticked after closing the tab')
        win.tool_actions['mito_tab'].setChecked(True)
        if not win.view_actions['mito_tab'].isChecked():
            raise AssertionError('View item not ticked by Tool')
        win.view_actions['mito_tab'].setChecked(False)
        shown = [k for k in win.tab_pages if k not in win.HIDDEN_TABS]
        if win.tab_open('mito_tab') or set(win.view_actions) != set(shown):
            raise AssertionError('View did not close the mitoROI tab')
        # View in the Tool menu's groups (v0.74)
        vgroups = [a.text() for a in win.view_menu.actions() if a.menu() is not None]
        if vgroups != ['검출', '추적', '측정'] \
                or win.view_actions['track_tab'] not in win.view_groups['추적'].actions() \
                or win.view_actions['frap_tab'] not in win.view_groups['측정'].actions():
            raise AssertionError(f'View groups: {vgroups}')
        # 마커 is its own fixed tab; the LUT tab scrolls as one page (no inner scroll)
        from PySide6.QtWidgets import QScrollArea
        lut_page = win.right_tabs.widget(0)
        if win.right_tabs.widget(1) is not win.marker_tab \
                or not win.marker_tab.isAncestorOf(win.markers) \
                or lut_page.isAncestorOf(win.markers) \
                or lut_page.widget().findChildren(QScrollArea):
            raise AssertionError('마커 tab / LUT tab scroll')
        # v0.75: 일괄 적용 is fixed at the bottom of the inspector (outside the page)
        if lut_page.widget().isAncestorOf(win.all_luts_btn) or not win.lut_footer.isAncestorOf(
                win.all_luts_btn):
            raise AssertionError('batch LUT action is not fixed at the inspector bottom')
        # a chip's × closes its feature tab (same as the View item)
        win.show_tab('roi_tab', focus=False)
        chip = next(c for c in win.right_tabs._chips() if c.text() == '세포질 ROI')
        chip.closeClicked.emit()
        app.processEvents()
        if win.tab_open('roi_tab') or win.view_actions['roi_tab'].isChecked():
            raise AssertionError('chip × did not close the 세포질 ROI tab')
        win.show_tab('roi_tab', focus=False)  # later checks expect it open
        # marker settings: save, change, load back (also through 불러오기)
        import json as _json
        win.markers.sb_len.setValue(7.5)
        win.markers.ts_prefix.setText('t=')
        mpath = out / 'markers.json'
        mpath.write_text(_json.dumps({'format': 'cytosol-viewer-markers', 'version': 1,
                                      'state': __import__('cytosol.project', fromlist=['x'])
                                      .widget_state(win.markers)}))
        win.markers.sb_len.setValue(0)
        win.markers.ts_prefix.setText('')
        if not win._is_marker_file(mpath) or win._is_preset(mpath):
            raise AssertionError('marker file detection')
        win.import_paths([mpath])
        if win.markers.sb_len.value() != 7.5 or win.markers.ts_prefix.text() != 't=':
            raise AssertionError('marker settings not loaded')
        win.markers.sb_len.setValue(0)
        win.markers.ts_prefix.setText('')
        # project file: everything back after closing the work
        from .cellroi import CellRois
        from .intensity import ParticleSettings
        it = win.current
        h, w = it.image.shape[-2:]
        lab = np.zeros((h, w), np.int32)
        lab[5:30, 5:30], lab[30:55, 30:60] = 1, 2
        it.cells = CellRois(lab, None, it.pixel_um, {1: 'ok', 2: 'edge'}, saturation=1.39)
        it.crops = [(2, 3, 20, 25)]
        it.group = 'grp'
        it.luts[1].vmax = 1234.5
        it.particle_settings = ParticleSettings(channel=it.channels[1], k=2.5)
        win.intensity_panel.expr.setText('cyto - particle')
        win.particle_panel.measure.batch_rows = [{'image': it.label, 'value': 1.5}]
        win.particle_panel.measure.set_channels_off([it.channels[0]])
        win.statusBar().showMessage('selftest step')
        n_coloc = len(it.coloc)
        win.open_figure()
        win.figure_win.spec.cells[0][0].item = it
        win.figure_win.spec.cells[0][0].region = (2, 3, 20, 25)
        win.figure_win.close()
        proj = out / 'selftest.cyproj'
        win.write_project_to(proj)
        n_log = len(win.worklog.entries)
        win.dirty = False
        win.new_project()
        if win.items or win.tab_open('coloc_tab') is None:
            raise AssertionError('new project left images')
        if not win.open_project(proj):
            raise AssertionError('project did not open')
        it = win.current
        if len(win.items) != 1 or it is None or it.image_id != win.items[0].image_id:
            raise AssertionError('project images')
        if not np.array_equal(it.cells.labels, lab) or it.cells.status != {1: 'ok', 2: 'edge'} \
                or it.cells.saturation != 1.39:
            raise AssertionError('project cell ROIs')
        if it.crops != [(2, 3, 20, 25)] or it.group != 'grp' or it.luts[1].vmax != 1234.5:
            raise AssertionError(f'project image settings {it.crops} {it.group} {it.luts[1].vmax}')
        if it.particle_settings is None or it.particle_settings.k != 2.5:
            raise AssertionError('project particle settings')
        if len(it.coloc) != n_coloc or win.intensity_panel.expr.text() != 'cyto - particle':
            raise AssertionError('project Coloc 2 results / tab settings')
        if win.particle_panel.measure.batch_rows != [{'image': it.label, 'value': 1.5}]:
            raise AssertionError('project measurement table')
        if win.particle_panel.measure.channels_off != {it.channels[0]} \
                or win.roi_panel.measure.channels_off:
            raise AssertionError('project measured channels')
        win.particle_panel.measure.set_channels_off(())
        if not win.tab_open('roi_tab') or win.tab_open('coloc_tab'):
            raise AssertionError(f'project tabs {win.open_tabs()}')
        if len(win.worklog.entries) < n_log or not any(
                e['action'] == 'selftest step' for e in win.worklog.entries):
            raise AssertionError('project work log')
        fig = win.figure_win.spec.cells[0][0] if win.figure_win is not None else None
        if fig is None or fig.item is not it or fig.region != (2, 3, 20, 25):
            raise AssertionError('project figure')
        win.figure_win.deleteLater()
        win.figure_win = None
        # 불러오기: saved ROI / crop files recognised and put back on the image
        from .crops import save_crop_rois
        rz = out / 'import' / 'roundtrip_RoiSet.zip'
        it.cells.save(rz, properties=it.id_properties())
        cz = save_crop_rois(out / 'import' / 'roundtrip_crops.zip', it.crops, it.id_properties())
        it.cells, it.crops = None, []
        win.import_paths([rz, Path(cz)])
        if it.cells is None or len(it.cells) != 2 or it.crops != [(2, 3, 20, 25)]:
            raise AssertionError('불러오기 did not restore ROIs / crops')
        it.cells, it.crops, it.particle_settings, it.group = None, [], None, ''
        win.particle_panel.spot_k.setValue(3.0)
        win.intensity_panel.expr.setText('')
        win._groups_changed()
        win.particle_panel.bind(it)
        win.roi_panel.bind(it)
        # channel 표시 checkboxes gathered in one row; all off / all on
        row = win.visibility
        if [p.visible.text() for p in row.panels] != list(win.current.channels):
            raise AssertionError('visibility row not labelled with the channel names')
        row.set_all(False)
        if any(lut.visible for lut in win.current.luts) or any(
                p.visible.isChecked() for p in row.panels):
            raise AssertionError('"all off" left a channel visible')
        row.set_all(True)
        if not all(lut.visible for lut in win.current.luts):
            raise AssertionError('"all on" left a channel hidden')
        # Figure window: each cell gets its own channel combination
        win.open_figure()
        fw = win.figure_win
        fw.table.setCurrentCell(0, 0)
        fw.src_combo.setCurrentIndex(fw.src_combo.findData(win.items.index(win.current)))
        cell = fw.current_cell()
        if cell.channels is not None or len(fw.chan_checks) != len(win.current.channels):
            raise AssertionError('figure cell channel checkboxes')
        fw._set_all_channels(False)
        fw.chan_checks[-1].setChecked(True)
        if cell.channels != [len(win.current.channels) - 1] or fw.merged_chk.isChecked():
            raise AssertionError(f'figure cell channel pick: {cell.channels}')
        fw.merged_chk.setChecked(True)
        if cell.channels is not None:
            raise AssertionError('figure cell did not go back to the main window channels')
        # inset region: .roi round trip and copy / paste into another cell
        from .figure import FigureCell, Inset, read_inset_rois, write_inset_rois

        cell.insets = [Inset((4, 5, 20, 21))]
        fw._refresh_inset_list(select=0)
        write_inset_rois(out / 'selftest_inset.roi', [(4, 5, 20, 21)])
        if read_inset_rois(out / 'selftest_inset.roi') != [(4, 5, 20, 21)]:
            raise AssertionError('inset .roi round trip')
        fw._copy_inset()
        fw.spec.add_col()
        other = fw.spec.cells[0][-1]
        other.copy_from(FigureCell(item=win.current))
        fw.rebuild_table()
        if fw._inset_clip is None:
            raise AssertionError('inset copy')
        fw.table.setCurrentCell(0, fw.spec.ncols - 1)
        fw._paste_inset()
        if [i.rect for i in other.insets] != [(4, 5, 20, 21)]:
            raise AssertionError(f'inset paste: {[i.rect for i in other.insets]}')
        # drag a box to move it; one box size for every image
        fw._inset_moved(0, 3, -2)
        if other.insets[0].rect != (7, 3, 23, 19):
            raise AssertionError(f'inset move: {other.insets[0].rect}')
        fw.box_w.setValue(10)
        fw.box_h.setValue(8)
        fw._size_to_all()
        sizes = {(x1 - x0, y1 - y0) for c in (cell, other) for x0, y0, x1, y1 in
                 (i.rect for i in c.insets)}
        if sizes != {(10, 8)} or other.insets[0].rect != (10, 7, 20, 15):
            raise AssertionError(f'inset size to all: {sizes}, {other.insets[0].rect}')
        if fw.cell_canvas.crop_size != (10, 8):
            raise AssertionError('fixed-size drawing not switched on')
        # brightness of one cell only: 자동 = LUT tab, own levels, Merged takes them
        it0 = win.current
        other.channels = [0]
        fw.rebuild_table()
        fw.table.setCurrentCell(0, fw.spec.ncols - 1)
        fw._fill_levels()
        lv = fw.level_rows
        lut0 = it0.luts[0]
        if [r.ch for r in lv] != [0] or not lv[0].auto.isChecked() \
                or abs(lv[0].max_spin.value() - lut0.vmax) > 1e-3 * max(1, abs(lut0.vmax)):
            raise AssertionError('figure level row does not show the LUT tab values')
        lv[0].auto.setChecked(False)
        if 0 not in other.levels:
            raise AssertionError('figure cell levels not switched to own values')
        lo, hi = lut0.vmin, lut0.vmin + (lut0.vmax - lut0.vmin) * 0.3
        fw.level_rows[0].max_spin.setValue(hi)
        if abs(other.levels[0][1] - fw.level_rows[0].max_spin.value()) > 1e-6:
            raise AssertionError(f'figure cell max not taken: {other.levels}')
        if np.allclose(other.image(), it0.composite(other.region, [0])):
            raise AssertionError('figure cell levels not used in its image')
        if (lut0.vmin, lut0.vmax) == other.levels[0]:
            raise AssertionError('LUT tab changed by a figure cell level')
        fw.table.setCurrentCell(0, 0)
        if not np.allclose(cell.image(), it0.composite(cell.region, cell.channels)):
            raise AssertionError('Merged cell does not start from the LUT tab')
        if fw.level_combos[0].count() != 3:
            raise AssertionError(f'level source dropdown: {fw.level_combos[0].count()} items')
        fw._level_source_chosen(0, 2)
        if cell.level_from.get(0) is not other or cell.channel_levels()[0] != other.levels[0]:
            raise AssertionError('Merged cell did not take the other cell levels')
        # inset with its own levels
        fw.level_target.setCurrentIndex(1)
        ins = cell.insets[0]
        lrow = fw.level_rows[-1]
        lrow.auto.setChecked(False)
        if lrow.ch not in ins.levels or lrow.ch in cell.levels:
            raise AssertionError(f'inset levels: {ins.levels}')
        ins.levels[lrow.ch] = (0.0, 1.0)
        import json
        from .figure import render_cell
        render_cell(cell, fw.spec, 80, 80)
        from .project import figure_dict, figure_from
        files = {}
        fd = json.loads(json.dumps(figure_dict(fw.spec, win.items, files)))
        from .figure import FigureSpec
        back = FigureSpec()
        back.rows, back.cols = list(fw.spec.rows), list(fw.spec.cols)
        figure_from(back, fd, win.items, lambda name: b'')
        bc, bo = back.cells[0][0], back.cells[0][-1]
        if bc.level_from.get(0) is not bo or bo.levels != other.levels \
                or bc.insets[0].levels != {lrow.ch: (0.0, 1.0)}:
            raise AssertionError('figure levels lost in the project round trip')
        fw._level_source_chosen(0, 0)
        fw.level_target.setCurrentIndex(1)
        fw._levels_all_auto()
        fw.level_target.setCurrentIndex(0)
        if cell.levels or cell.level_from or ins.levels:
            raise AssertionError('figure levels not back to 자동')
        # drag and drop: images from the main list / files onto cells, cells moved
        from PySide6.QtCore import QByteArray, QMimeData, QUrl
        from .figure_window import CELL_MIME
        from .image_tree import ROWS_MIME
        kept = fw.spec
        fw.spec = FigureSpec()
        fw.spec.add_col()
        fw.spec.add_row()
        fw.rebuild_table()
        leaves = [win.file_list._leaves[k] for k in range(min(2, len(win.items)))]
        md = win.file_list.mimeData(leaves)
        if bytes(md.data(ROWS_MIME)).decode() != ','.join(str(k) for k in range(len(leaves))):
            raise AssertionError('image list drag data')
        fw.drop_on(md, 0, 1)  # fills (0, 1) then wraps to (1, 0)
        a = fw.spec.cells[0][1]
        if a.item is not win.items[0] or (len(leaves) > 1 and
                                          fw.spec.cells[1][0].item is not win.items[1]):
            raise AssertionError('images dropped from the list not placed in order')
        mc = QMimeData()
        mc.setData(CELL_MIME, QByteArray(b'0,1'))
        fw.move_whole.setChecked(False)  # only the cell moves
        fw.drop_on(mc, 1, 1)
        if fw.spec.cells[1][1] is not a or fw.spec.cells[0][1].item is not None:
            raise AssertionError('cell drag did not move only that cell')
        fw._move('row', -1)  # ▲ with the box off: just this cell
        if fw.spec.cells[0][1] is not a or fw.spec.cells[1][1].item is not None:
            raise AssertionError('▲ with 행/열 전체 off moved more than the cell')
        fw.move_whole.setChecked(True)
        row0 = list(fw.spec.cells[0])
        fw.table.setCurrentCell(0, 1)
        fw._move('row', 1)  # the whole row (all channels) moves
        if fw.spec.cells[1] != row0:
            raise AssertionError('▼ with 행/열 전체 on did not move the row')
        mc.setData(CELL_MIME, QByteArray(b'1,1'))
        fw.drop_on(mc, 0, 0, copy=True)
        if fw.spec.cells[0][0].item is not a.item or fw.spec.cells[1][1] is not a:
            raise AssertionError('Option-drag did not copy the cell')
        from PIL import Image as PILImage
        png = out / 'selftest_drop.png'
        PILImage.fromarray(np.full((12, 16, 3), 200, np.uint8)).save(png)
        mf = QMimeData()
        mf.setUrls([QUrl.fromLocalFile(str(png))])
        if not fw.can_drop(mf):
            raise AssertionError('figure window refuses a dropped PNG')
        fw.drop_on(mf, 0, 1)
        if fw.spec.cells[0][1].rgb is None or fw.spec.cells[0][1].name != png.name:
            raise AssertionError('dropped PNG not placed in the cell')
        fw.spec = kept
        fw.rebuild_table()
        fw.close()
        # every ROI tab measures and follows ROI edits; particles from their own tab
        from .cellroi import segment_cells
        own = _synthetic_item()
        p0 = own.planes()
        own.cells = segment_cells(p0[1], p0[0], own.pixel_um)
        own.cells.renumber()
        win._add_item(own)
        win.file_list.setCurrentRow(len(win.items) - 1)
        win.show_tab('roi_tab')
        app.processEvents()
        cm = win.roi_panel.measure
        cm.refresh(force=True)
        if len(cm.rows) != 3 * len(own.cells):
            raise AssertionError(f'cell intensity rows {len(cm.rows)} for {len(own.cells)} cells')
        # measured channels: one check box per channel, only checked ones in the rows
        names = list(own.channels)
        if [b.text() for b in cm._chan_boxes] != names:
            raise AssertionError(f'channel check boxes {[b.text() for b in cm._chan_boxes]}')
        cm._chan_boxes[0].setChecked(False)
        cm.refresh(force=True)
        cols = ' '.join(cm.rows[0])
        if names[0] in cols or names[1] not in cols or cm.channels_off != {names[0]}:
            raise AssertionError(f'unchecked channel still measured: {list(cm.rows[0])}')
        for b in cm._chan_boxes:
            b.setChecked(False)
        cm.refresh(force=True)
        if cm.rows or '채널' not in cm.info.text():
            raise AssertionError('rows measured with no channel checked')
        for b in cm._chan_boxes:
            b.setChecked(True)
        cm.refresh(force=True)
        if cm.channels_off or len(cm.rows) != 3 * len(own.cells):
            raise AssertionError('channels not measured again after re-checking')
        # 세포질 ROI: hover label, 자동 fields hold the values in use, 수동 mode,
        # size range estimated from every image
        rp = win.roi_panel
        rp.draw_overlay()
        l1 = own.cells.ids()[0]
        hx, hy = own.cells.centroid(l1)
        info = rp.hover_info(hx, hy)
        if not info or not info[0].startswith(f'cell{l1:03d}') or 'µm²' not in info[0]:
            raise AssertionError(f'ROI hover label: {info}')
        rp.show_auto_values(own)
        if not rp.sat_auto.isChecked() or rp.sat.value() <= 0 or not rp.sat.isEnabled():
            raise AssertionError('automatic saturation not shown in its field')
        auto_thr = rp._auto_thresholds(own)['cell']
        if abs(rp.thr['cell']['spin'].value() - auto_thr) > 0.01:
            raise AssertionError('automatic cell threshold not shown in its field')
        rp.mode_tabs.setCurrentIndex(1)
        rp.man['cell']['spin'].setValue(30)
        man = rp._detect(own, rp.roles(own))
        if (man.labels > 0).sum() != ndi_fill(own.planes()[rp.roles(own)['bg']] >= 30).sum():
            raise AssertionError('수동 mode is not "at or above the threshold"')
        rp.mode_tabs.setCurrentIndex(0)
        # live preview: a background detection drawn instead of the ROIs
        import time as _time
        rp.live.setChecked(True)
        rp._live_timer.stop()
        rp._live_start()
        t_end = _time.time() + 30
        while rp._live is None and _time.time() < t_end:
            app.processEvents()
            _time.sleep(0.02)
        if rp._live is None or rp._hover_rois is not rp._live[1]:
            raise AssertionError('live preview did not show a detection')
        rp.min_cell.setValue(120)  # a slider under the field follows it
        if rp._size_sliders[rp.min_cell].value() <= 0:
            raise AssertionError('size slider did not follow its field')
        rp.live.setChecked(False)
        rp._live_timer.stop()
        if rp._live is not None:
            raise AssertionError('live preview not cleared when switched off')
        rp.size_auto.setChecked(True)
        rp.nuc_size_auto.setChecked(True)
        if not 0 < rp.min_cell.value() <= rp.max_cell.value():
            raise AssertionError(f'size range estimate {rp.min_cell.value()}–{rp.max_cell.value()}')
        # 자동: each image gets its own range, shown in the fields
        from PySide6.QtWidgets import QMessageBox as _MB
        from . import theme as _theme
        from . import ui as _ui
        _q, _cd, _uq = _MB.question, _theme.confirm_destructive, _ui.question
        _MB.question = staticmethod(lambda *a, **k: _MB.StandardButton.Yes)
        _ui.question = lambda *a, **k: _MB.question(*a, **k)  # the app asks through ui
        _theme.confirm_destructive = lambda *a, **k: True
        kept = [(it, it.cells, it.roi_roles) for it in win.items]
        try:
            rp.detect_current()
            own_sizes = rp.last_sizes
            if own_sizes is None or rp.max_cell.value() != np.ceil(own_sizes[0][1] * 10) / 10:
                raise AssertionError(f'per-image size range not used / shown: {own_sizes}')
            rp.size_auto.setChecked(False)
            rp.nuc_size_auto.setChecked(False)
            # manual range, several images: asked whether all get the same range
            two = [(own, dict(rp.roles(own)))] * 2
            rp._jobs = lambda src: list(two)
            asked = []
            _MB.question = staticmethod(
                lambda *a, **k: asked.append(a[2]) or (
                    _MB.StandardButton.No if '같은 크기 범위' in a[2] else _MB.StandardButton.Yes))
            rp.detect_all()
            if not any('같은 크기 범위' in t for t in asked) or rp.last_sizes is None:
                raise AssertionError(f'모든 이미지 did not ask about the size range: {asked}')
            asked.clear()
            _MB.question = staticmethod(
                lambda *a, **k: asked.append(a[2]) or _MB.StandardButton.Yes)
            rp.detect_all()
            if rp.last_sizes is not None:
                raise AssertionError('same range for all images not applied')
        finally:
            _MB.question = _q
            _ui.question = _uq
            _theme.confirm_destructive = _cd
            rp.__dict__.pop('_jobs', None)
            for it, cells, roles in kept:
                it.cells, it.roi_roles = cells, roles
            rp.refresh_list()
        rp.size_auto.setChecked(False)
        rp.nuc_size_auto.setChecked(False)
        # 자르기 tool: a line across a cell splits it, undo restores it
        n0 = len(own.cells)
        cx, cy = own.cells.centroid(own.cells.ids()[0])
        rp.selected = 0
        rp._lasso('cut', np.array([(cx - 60, cy + 25), (cx + 60, cy + 25)]))
        if len(own.cells) != n0 + 1:
            raise AssertionError(f'자르기 tool: {n0} -> {len(own.cells)} cells')
        rp.undo()
        if len(own.cells) != n0:
            raise AssertionError('자르기 not undone')
        # 합치기: Shift+click two neighbouring cells, then M; undo splits them again
        rp._lasso('cut', np.array([(cx - 60, cy + 25), (cx + 60, cy + 25)]))
        a, b = own.cells.ids()[0], own.cells.ids()[-1]
        rp.select(a)
        bx, by = own.cells.centroid(b)
        rp._canvas_shift_click(bx, by)
        if rp.selection() != {a, b}:
            raise AssertionError(f'Shift+click selection {rp.selection()} != {{{a}, {b}}}')
        rp.merge_selected()
        if len(own.cells) != n0 or b in own.cells.ids():
            raise AssertionError(f'합치기: {len(own.cells)} cells, ids {own.cells.ids()}')
        rp.undo()
        rp.undo()
        if len(own.cells) != n0:
            raise AssertionError('합치기 / 자르기 not undone')
        # 핵 다시 찾기: cell ROIs untouched, one nucleus per cell; a manual
        # threshold for one cell is kept by 모든 세포
        before = own.cells.labels.copy()
        rp.redetect_all()
        c = own.cells
        if not np.array_equal(c.labels, before) or set(c.nuc_thr) != set(c.ids()):
            raise AssertionError('핵 다시 찾기 changed the cell ROIs or skipped cells')
        from skimage.measure import label as _lab
        if any(_lab(c.nuclei == l).max() > 1 for l in c.ids()):
            raise AssertionError('핵 다시 찾기: a cell got more than one nucleus piece')
        a = c.ids()[0]
        rp.select(a)
        if not rp.cn_auto.isChecked() or abs(rp.cn_spin.value() - c.nuc_thr[a][0]) > 0.01:
            raise AssertionError('핵 threshold field does not show the selected cell\'s value')
        rp.cn_auto.setChecked(False)
        rp.cn_spin.setValue(c.nuc_thr[a][0] * 1.2)
        rp._cn_apply_manual()
        rp.redetect_all()
        if c.nuc_thr[a][1] or abs(c.nuc_thr[a][0] - rp.cn_spin.value()) > 0.01:
            raise AssertionError(f'manual nucleus threshold of cell {a} not kept: {c.nuc_thr[a]}')
        rp.cn_auto.setChecked(True)  # back to automatic for the selected cell
        if not c.nuc_thr[a][1]:
            raise AssertionError('자동 not restored for the selected cell')
        rp.select(0)
        rp.min_cell.setValue(80)
        rp.max_cell.setValue(0)
        rp.min_nuc.setValue(15)
        rp.max_nuc.setValue(0)
        rp.man['cell']['spin'].setValue(0)
        win.show_tab('particle_tab')
        pp = win.particle_panel
        pp.part_channel.setCurrentIndex(1)
        pp.part_on.setChecked(True)
        pp.refresh()
        pp.measure.refresh(force=True)
        if own.particle_settings is None or own.particles is None:
            raise AssertionError('particle ROIs not defined from the panel')
        if pp.contour_value() != 0.5 or win.canvas._contour_item is None:
            raise AssertionError('iso-contour shape not on by default or not drawn')
        if pp.intensity_value() is not None:
            raise AssertionError('intensity not on pixel ROIs by default')
        pix = {r['roi']: r['area_px'] for r in pp.measure.rows if r['region'] == 'particle'}
        pp.int_contour.setChecked(True)
        pp.measure.refresh(force=True)
        iso = [r for r in pp.measure.rows if r['region'] == 'particle']
        if not iso or any(r.get('particle_intensity_roi') != 'iso-contour 0.5'
                          or r['area_px'] > pix[r['roi']] for r in iso):
            raise AssertionError(f'contour intensity rows {iso[:1]}')
        pp.int_pixel.setChecked(True)
        pp.measure.refresh(force=True)
        if len(pp.measure.rows) != 2 * len(own.cells) \
                or 'n_particles' not in pp.measure.rows[0]:
            raise AssertionError(f'particle rows: {len(pp.measure.rows)}')
        win.show_tab('intensity_tab')
        ip = win.intensity_panel
        ip.expr.setText('cyto - particle; cell & particle')
        ip.measure.refresh(force=True)
        ip.draw_regions()
        if len(ip.measure.rows) != 2 * len(own.cells):
            raise AssertionError(f'logic rows: {len(ip.measure.rows)}')
        if win.canvas._logic_item is None:
            raise AssertionError('logic regions not drawn')
        win.roi_panel.select(own.cells.ids()[0])
        win.roi_panel.delete_selected()
        ip.measure.current_rows()
        if len(ip.measure.rows) != 2 * len(own.cells):
            raise AssertionError('intensity did not follow the deleted cell')
        for box in win._measure_boxes():
            res = box.measure_items(win.items)
            if not res.get(id(own)):
                raise AssertionError(f'{box.suffix}: all-image measurement skipped the image')
            box.save_item(own, out / 'intensity_gui', res[id(own)])
        # distance bands from the nucleus: n bands per cell, particles per band, graph
        # (own 등거리 띠 tab since v0.60, opened from Tool › 등거리 띠; no longer in 세포질 ROI)
        if win.roi_panel.findChildren(type(win.bands_panel)) or hasattr(win.roi_panel, 'bands'):
            raise AssertionError('distance bands still in the 세포질 ROI tab')
        win.show_tab('bands_tab')
        app.processEvents()
        if not win.tab_current('bands_tab') or '등거리 띠' not in {
                a.title() for a in win.tool_menu.findChildren(__import__("PySide6.QtWidgets", fromlist=["QMenu"]).QMenu)}:
            raise AssertionError('no 등거리 띠 tab / Tool menu')
        bp = win.bands_panel
        bm = bp.bands_measure
        bp.band_n.setValue(5)
        bm.refresh(force=True)
        cells_nuc = [l for l in own.cells.ids() if (own.cells.nuclei == l).any()]
        bands = {r['band'] for r in bm.rows}
        if len(bm.rows) != 5 * len(cells_nuc) or bands != set(range(1, 6)) \
                or 'n_particles' not in bm.rows[0] or 'distance_rel' not in bm.rows[0]:
            raise AssertionError(f'band rows: {len(bm.rows)} for {len(cells_nuc)} cells, {bands}')
        area = sum(r['area_px'] for r in bm.rows)
        cyto = sum(((own.cells.labels == l) & (own.cells.nuclei != l)).sum() for l in cells_nuc)
        if area != cyto:
            raise AssertionError(f'bands cover {area} px of {cyto} cytosol px')
        if bp.graph_x.currentText() != 'distance_rel' or not bp.graph_y.currentText().endswith('_Mean') \
                or not bp.ax.lines:
            raise AssertionError(f'band graph {bp.graph_x.currentText()} / {bp.graph_y.currentText()}')
        bp.graph_y.setCurrentIndex(bp.graph_y.findText('n_particles'))
        if bp.graph_y.currentText() != 'n_particles' or not bp.ax.lines:
            raise AssertionError('graph axis not switched to a particle value')
        if hasattr(ip, 'bands_measure') or 'bands' in {a.text() for a in win.tool_menu.actions()}:
            raise AssertionError('distance bands still in the 강도 측정 tab')
        bp.show_bands.setChecked(True)
        bp.draw_regions()
        if win.canvas._logic_item is None:
            raise AssertionError('bands not drawn on the image in the 등거리 띠 tab')
        win.show_tab('roi_tab')
        app.processEvents()
        bp.draw_regions()
        if win.canvas._logic_item is not None:
            raise AssertionError('bands still drawn in the 세포질 ROI tab')
        win.show_tab('bands_tab')
        app.processEvents()
        bp.show_bands.setChecked(False)
        bp.draw_regions()
        if win.canvas._logic_item is not None:
            raise AssertionError('bands still drawn after switching them off')
        win.show_tab('intensity_tab')
        app.processEvents()
        bp.fig.savefig(out / 'intensity_gui' / 'bands.png')
        # bands and the measurement table in the graph editor: a line per cell + mean ± SD
        gw = win.open_graph('bands')
        if gw is None or gw.spec.series[0].split != 'cell' or gw.spec.series[-1].agg != 'mean':
            raise AssertionError('band graph in the graph editor')
        gw.close()
        gw = win.open_graph('intensity')
        if gw is None or gw.spec.chart != 'bar' or not gw.spec.series[0].y:
            raise AssertionError('measurement graph in the graph editor')
        gw.close()
        bp.band_n.setValue(10)
        from .lut import item_stem
        stem = item_stem(own)
        for name in ('cell_intensity.csv', 'particle_intensity.csv', 'intensity.csv', 'bands.csv',
                     'RoiSet.zip', 'particles.zip', 'particles_contour.zip', 'regions.zip',
                     'image.png'):
            if not (out / 'intensity_gui' / f'{stem}_{name}').exists():
                raise AssertionError(f'missing {stem}_{name}')
        # user-named groups: group column, per-image / per-group summaries, saved and restored
        from .groups import GROUP_FILE, apply_groups, read_groups, summarize, write_groups
        win.set_group([own], 'ctrl')
        leaf = win.file_list.item(win.items.index(own))
        if leaf.text(0) != own.label or leaf.parent() is None or not leaf.parent().text(0).startswith('ctrl'):
            raise AssertionError('group not shown as a folder in the list')
        from .groups import auto_groups, suggest_name
        if suggest_name(['abc', 'abc_0001', 'abc_0002.tif']) != 'abc' \
                or auto_groups(['abc', 'abc_0001', 'x', 'abc_0002']) != {0: 'abc', 1: 'abc', 3: 'abc'}:
            raise AssertionError('group name from file names')
        pm = pp.measure
        pm.batch_rows = [r for rs in pm.measure_items([own]).values() for r in rs]
        if not pm.batch_rows or pm.batch_rows[0].get('group') != 'ctrl':
            raise AssertionError('no group column in particle rows')
        win.set_group([own], 'treated')
        if pm.batch_rows[0]['group'] != 'treated':
            raise AssertionError('rows did not follow the renamed group')
        summ = summarize(pm.batch_rows, False)
        mean = [r for r in summ if r['parameter'] == 'n_particles' and r['region'] == 'particle']
        vals = [r['n_particles'] for r in pm.batch_rows if r['region'] == 'particle']
        if len(mean) != 1 or mean[0]['group'] != 'treated' or mean[0]['n'] != len(vals) \
                or abs(mean[0]['mean'] - np.mean(vals)) > 1e-6 or mean[0]['max'] != max(vals):
            raise AssertionError(f'group summary: {mean}')
        pm._fill_table()
        tabs = {n: r for n, _u, r in pm.data_tables()}
        if len(tabs.get('입자 ROI · 그룹 요약', [])) != len(summ) or pm._data_lay.count() != 3:
            raise AssertionError(f'summary not in the 데이터 card: {list(tabs)}')
        files = pm.write_summaries(out / 'intensity_gui', pm.batch_rows)
        if len(files) != 2:
            raise AssertionError(f'summary files {files}')
        write_groups(out / 'intensity_gui' / GROUP_FILE, win.items)
        own.group = ''
        if apply_groups(win.items, read_groups(out / 'intensity_gui' / GROUP_FILE)) != 1 \
                or own.group != 'treated':
            raise AssertionError('groups not restored')
        win.set_group([own], '')
        pm.view.setCurrentIndex(0)
        # particles over the whole image of an image without cell ROIs
        bare = _synthetic_item()
        gy, gx = np.mgrid[0:256, 0:256]
        for cy, cx in ((60, 60), (80, 190), (170, 110), (190, 130)):  # a few particles in the GFP cells
            bare.image.data[1, 0] += (300 * np.exp(-((gy - cy) ** 2 + (gx - cx) ** 2) / 4.5)).astype(np.uint16)
        bare._planes = None  # the spots added after the planes were cached
        win._add_item(bare)
        win.file_list.setCurrentRow(len(win.items) - 1)
        win.show_tab('particle_tab')
        app.processEvents()
        if pp.within.currentData() != 'image':
            raise AssertionError('whole image not preselected without cell ROIs')
        pp.part_channel.setCurrentIndex(1)
        pp.part_on.setChecked(True)
        pp.refresh()
        pp.measure.refresh(force=True)
        if bare.particles is None or not bare.particles.mask.any():
            raise AssertionError(f'no particles over the whole image {pp.settings()} {bare.particles and bare.particles.info}')
        if len(pp.measure.rows) != 2 or pp.measure.rows[0]['roi'] != 'image':
            raise AssertionError(f'whole-image particle rows: {pp.measure.rows}')
        res = pp.measure.measure_items(win.items)
        if not res.get(id(bare)) or not res.get(id(own)):
            raise AssertionError('all-image particle measurement skipped an image')
        pp.measure.save_item(bare, out / 'particles_whole', res[id(bare)])
        if not (out / 'particles_whole' / f'{item_stem(bare)}_particles.zip').exists():
            raise AssertionError('whole-image particle ROIs not saved')
        # one row per particle, with shape
        pp.per_particle.setChecked(True)
        pp.measure.refresh(force=True)
        n_part = sum(bare.particles.counts(pp.cells_for(bare)).values())
        if len(pp.measure.rows) != n_part or 'circularity' not in pp.measure.rows[0] \
                or pp.measure.rows[0]['roi'] != 'image':
            raise AssertionError(f'per-particle rows {len(pp.measure.rows)} for {n_part}')
        res = pp.measure.measure_items([own, bare])
        pp.measure.save_item(own, out / 'particles_shape', res[id(own)])
        if not (out / 'particles_shape' / f'{item_stem(own)}_particle_shape.csv').exists():
            raise AssertionError('per-particle CSV not saved')
        pp.per_cell.setChecked(True)
        from .intensity import is_particle_file, is_region_file
        rz = out / 'intensity_gui' / f'{stem}_regions.zip'
        if not is_region_file(rz) or is_particle_file(rz):
            raise AssertionError('region ROI file not recognised')
        # multi-select removal
        win.add_files([out / 'selftest.TCF'])
        win.add_files([out / 'selftest.TCF'])
        n = len(win.items)
        win.apply_auto_groups({'tcf': win.items[-2:]})
        folder = win.file_list.item(n - 1).parent()
        win.file_list.clearSelection()
        folder.setSelected(True)
        if win.file_list.selected_rows() != [n - 2, n - 1] or win.file_list.selected_group() != 'tcf':
            raise AssertionError('group folder selection')
        # image list context menu: group actions only for a multiple selection,
        # the destructive remove last
        def menu_texts():
            return [a.text() for a in win.list_menu().actions() if not a.isSeparator()]
        win.file_list.clearSelection()
        win.file_list.item(n - 2).setSelected(True)
        one = menu_texts()
        win.file_list.item(n - 1).setSelected(True)
        two = menu_texts()
        win.file_list.clearSelection()
        win.file_list.setCurrentRow(n - 1)
        # the remove glyph at the end of a row asks first (confirmation)
        asked = []
        win.confirm_remove_selected, keep = (lambda: asked.append(1)), win.confirm_remove_selected
        win.file_list.removeClicked.emit(n - 1)
        win.confirm_remove_selected = keep
        if any('그룹' in t for t in one) or not asked or '그룹 지정…' not in two \
                or not two[-1].startswith('이미지를 목록에서 제거'):
            raise AssertionError(f'list menu: {one} / {two}')
        win.file_list.clearSelection()
        win.file_list.setCurrentRow(n - 1)
        win.file_list.item(n - 2).setSelected(True)
        win.remove_selected()
        app.processEvents()
        if len(win.items) != n - 2 or win.file_list.count() != n - 2 \
                or win.current is not win.items[-1]:
            raise AssertionError('multi-select removal')
        win.file_list.selectAll()
        win.remove_selected()
        if win.items or win.current is not None or row.panels:
            raise AssertionError('removing every image left state behind')
        win.close()

    def bleach_info():
        from .imageinfo import (czi_bleach_info, czi_bleach_rois, is_bleach_file,
                                load_bleach_rois, summarize)
        from .lut import ImageItem, export_item
        from .render import OutlineStyle
        xml = ('<ImageDocument><Metadata><Experiment><BleachingSetup IsActivated="true">'
               '<ExtensionSettings><Iterations>2</Iterations></ExtensionSettings></BleachingSetup>'
               '<TimelineElement Id="1"><Duration>0.2</Duration><EventInformation><Bleaching>'
               '<BleachingType>TimedBleaching</BleachingType><BleachingRegions><BleachRegion>'
               '<Name>Region 1</Name><BleachRegionGeometryString>F1M60,40C71,40 80,49 80,60'
               'C80,71 71,80 60,80 49,80 40,71 40,60 40,49 49,40 60,40z</BleachRegionGeometryString>'
               '<Laserlines><Laserline><Wavelength>405</Wavelength><Intensity>10</Intensity>'
               '</Laserline></Laserlines></BleachRegion></BleachingRegions></Bleaching>'
               '</EventInformation><Bounds StartT="3" /></TimelineElement></Experiment>'
               '</Metadata></ImageDocument>')
        rois = czi_bleach_rois(xml)
        info = czi_bleach_info(xml, [(1.0, 'BLEACH_START'), (1.2, 'BLEACH_STOP')],
                               [0.0, 0.5, 0.9, 1.3, 1.8])
        x0, y0, x1, y1 = rois[0].bounds()
        if len(rois) != 1 or abs(x0 - 40) > 0.5 or abs(y1 - 80) > 0.5 or rois[0].lasers != [(405.0, 10.0)]:
            raise AssertionError(f'bleach ROI parse: {rois}')
        if info['frames_after'] != [3] or info['count'] != 1:
            raise AssertionError(f'bleach events: {info}')
        it = ImageItem(path=item.path, image=item.image, label='bleach')
        it.luts = item.luts
        it.bleach_rois = rois
        rgb = it.decorate(it.composite(), outline=OutlineStyle(color=(1, 1, 0), thickness_px=2))
        if not ((rgb[..., 0] > 0.9) & (rgb[..., 1] > 0.9) & (rgb[..., 2] < 0.1)).any():
            raise AssertionError('bleach outline not drawn')
        files = export_item(it, out / 'export_bleach', crops=False, raw_stack=False)
        zips = [f for f in files if f.endswith('_bleach_rois.zip')]
        if not zips or not is_bleach_file(zips[0]) or len(load_bleach_rois(zips[0])) != 1:
            raise AssertionError(f'bleach ROI file: {files}')
        s = summarize(it)
        if not any(sec == 'Bleach ROI' for sec, _, _ in s.general):
            raise AssertionError('bleach ROI missing from the summary')
        return f'{len(s.general)} info rows, {Path(zips[0]).name}'

    def frap_step():
        import csv

        from PySide6.QtWidgets import QApplication

        from . import frap
        from .app import MainWindow
        from .project import image_entry

        # ImageJ OvalRoi.getMask (ij 1.54f) of makeOval(3, 4, 7, 7)
        m = frap.FrapRoi('oval', 3, 4, 7, 7).local_mask()[2]
        if ''.join('1' if v else '0' for v in m.ravel()) != \
                '0011100011111011111111111111111111101111100011100':
            raise AssertionError('oval mask differs from ImageJ')
        app = QApplication.instance() or QApplication([sys.argv[0]])
        win = MainWindow()
        win.show()
        items = [_frap_item('frapA', 0.7, 0.15, file_roi=True),
                 _frap_item('frapB', 0.6, 0.2, seed=1), _frap_item('frapC', 0.8, 0.1, seed=2)]
        for it in items:
            it.group = 'WT'
            win._add_item(it)
        win.file_list.setCurrentRow(0)
        app.processEvents()
        win.tool_actions['frap_tab'].setChecked(True)
        app.processEvents()
        fp = win.frap_panel
        c = fp.curve
        if c is None or c.fit is None:
            raise AssertionError('FRAP curve not measured when the tab opened')
        st = items[0].frap
        if st.source != 'file' or st.bleach_frame != 5 or set(st.rois) != set(frap.ROI_NAMES):
            raise AssertionError(f'FRAP auto placement: {st.source}, frame {st.bleach_frame}, {list(st.rois)}')
        s1 = c.summary()
        if abs(s1['mobile_fraction'] - 0.7) > 0.05 or abs(s1['k_per_s'] - 0.15) > 0.03:
            raise AssertionError(f'FRAP fit: {s1}')
        if len(win.canvas._frap) != 3:
            raise AssertionError('FRAP ROIs not drawn on the image')
        # legend in its own column beside the live plot, long names never squeeze the axes (v0.77)
        lb = win.live_box
        c.label = 'a very long FRAP image name, pH 7.5, 150 mM NaCl, 5 % PEG_0001_LSM ' * 2
        fp._replot()
        lb.refresh()
        app.processEvents()
        if not lb.legend.isVisibleTo(lb) or not lb.legend.entries or fp.ax.get_legend() is not None:
            raise AssertionError('FRAP legend not beside the live plot')
        lb.set_plot_height(300)
        lb.set_legend_width(120)
        app.processEvents()
        # the legend gets 120 or what is left beside the plot's minimum width
        want = min(120, sum(lb.split.sizes()) - lb.plots.minimumWidth())
        if lb.plots.height() != 300 or abs(lb.split.sizes()[0] - want) > 2:
            raise AssertionError(f'live plot not resized: {lb.split.height()} {lb.split.sizes()}')
        lb.set_plot_height(150)
        if True:  # saved figure: legend wraps, axes keep their width
            from matplotlib.figure import Figure as _Fig
            from matplotlib.backends.backend_agg import FigureCanvasAgg as _Agg
            f = _Fig(figsize=(4, 3.4), dpi=100, layout='constrained')
            _Agg(f)
            ax = f.add_subplot(111)
            frap.draw_curve(ax, c, True)
            f.canvas.draw()
            if ax.get_position().width < 0.6:
                raise AssertionError(f'FRAP figure axes squeezed by the legend: {ax.get_position().width:.2f}')
        c.label = items[0].label
        # ROI card = settings rows; the file's own bleach region has no 지름 row
        rf = fp._roi_form
        if not rf.property('hig_settings') or rf.isRowVisible(fp._bleach_d_row) \
                or rf.isRowVisible(fp._file_roi) or fp._control_d.isHidden():
            raise AssertionError('FRAP ROI card rows')
        if fp._data_form.isRowVisible(fp.drift_mode) != fp.drift.isChecked():
            raise AssertionError('FRAP drift rows not following the switch')
        # pre-bleach = 1, first post-bleach frame = 0 (the default normalization)
        if c.normalize != 'full' or abs(c.values[5]) > 1e-9 or abs(np.mean(c.values[:5]) - 1) > 1e-9:
            raise AssertionError(f'FRAP 0-1 normalization: {c.normalize}, {c.values[:7]}')
        # Control: a neighbouring condensate by default, the bleached one when chosen
        ccx, ccy = st.rois['control'].center()
        if fp.control_src.currentData() != 'other' or np.hypot(ccx - 90, ccy - 80) < 21:
            raise AssertionError(f'FRAP control not on another condensate: {ccx, ccy}')
        fp.control_src.setCurrentIndex(fp.control_src.findData('same'))
        app.processEvents()
        ccx, ccy = st.rois['control'].center()
        if np.hypot(ccx - 90, ccy - 80) > 20 or np.hypot(ccx - 98, ccy - 80) < 6:
            raise AssertionError(f'FRAP control not in the bleached condensate: {ccx, ccy}')
        fp.control_src.setCurrentIndex(fp.control_src.findData('other'))
        app.processEvents()
        c = fp.curve
        # the background is the bleach ROI's size, away from the condensates
        b, g = st.rois['bleach'], st.rois['background']
        if g.size() != b.size() or c.means['background'][0] > 150:
            raise AssertionError(f'FRAP background: {g}, {c.means["background"][0]}')
        # dragging a ROI: values follow, its 자동 turns off
        before = c.means['control'].copy()
        win.canvas.frapDragging.emit('control', 40, 0)
        win.canvas.frapMoved.emit('control', 40, 0)
        app.processEvents()
        if st.auto['control'] or np.allclose(fp.curve.means['control'], before):
            raise AssertionError('moving the control ROI did not update the values')
        fp.reset_auto()
        app.processEvents()
        # detected bleach (no file record) on another image
        win.file_list.setCurrentRow(1)
        app.processEvents()
        st2 = items[1].frap
        if st2 is None or st2.source != 'detected' or st2.bleach_frame != 5:
            raise AssertionError(f'FRAP bleach detection: {st2 and (st2.source, st2.bleach_frame)}')
        bx, by = st2.rois['bleach'].center()
        if abs(bx - 98.5) > 2 or abs(by - 80.5) > 2:
            raise AssertionError(f'FRAP detected bleach at {bx, by}')
        # group mean with error bars and the one-step summary save
        fp.view.setCurrentIndex(fp.view.findData('groups'))
        app.processEvents()
        if 'n=3' not in fp.summary.text():
            raise AssertionError(f'FRAP group summary: {fp.summary.text()}')
        # every image normalized on its own (pre-bleach = 1, first post-bleach frame = 0), then averaged
        g0 = fp.groups()[0]
        for c in g0.members:
            if c.normalize != 'full' or abs(c.values[c.bleach_frame]) > 1e-9 \
                    or abs(np.mean(c.values[:c.bleach_frame]) - 1) > 1e-9:
                raise AssertionError(f'FRAP per-image normalization: {c.normalize}, {c.values[:7]}')
        if abs(g0.mean[g0.offset == 0][0]) > 1e-9:
            raise AssertionError(f'FRAP group mean of normalized images: {g0.mean[:7]}')
        # groups picked for the graph
        rows = fp.group_rows()
        box = rows.get('WT')
        if box is None or not fp._group_pick.isVisibleTo(fp) or fp.group_table.item(0, 1).text() != '3':
            raise AssertionError(f'FRAP group table: {list(rows)}')
        from PySide6.QtCore import Qt

        box.setCheckState(Qt.CheckState.Unchecked)
        app.processEvents()
        if fp.shown(fp.groups()) or 'WT' not in fp.hidden_groups():
            raise AssertionError('FRAP group not hidden from the graph')
        fp._tick_all(True)
        app.processEvents()
        if fp.hidden_groups() or rows['WT'].checkState() != Qt.CheckState.Checked:
            raise AssertionError('FRAP groups not all shown again')
        files = fp.save_all(out / 'frap', ask=False)
        names = {Path(f).name for f in files}
        need = {'frap_summary.csv', 'frap_summary.png', 'frap_groups.png', 'frap_group_curves.csv',
                'frap_formulas.txt',
                'frapA_frap.csv', 'frapA_frap_rois.zip'}
        if not need <= names:
            raise AssertionError(f'FRAP summary save: {sorted(names)}')
        with open(out / 'frap' / 'frap_summary.csv', encoding='utf-8') as f:
            text = f.read()
        if '# R(t) = (B(t) - BG(t)) / (C(t) - BG(t))' not in text:
            raise AssertionError('FRAP summary CSV without the formulas')
        with open(out / 'frap' / 'frap_summary.csv', encoding='utf-8') as f:
            rows = [r for r in csv.reader(f) if r and not r[0].startswith('#')]
        head = rows[0]
        mean = next(r for r in rows if r[0] == 'group' and r[4] == 'mean')
        mf = float(mean[head.index('mobile_fraction')])
        if abs(mf - 0.7) > 0.06 or not mean[head.index('half_time_s')]:
            raise AssertionError(f'FRAP group mobile fraction {mf}')
        roi_zip = next(f for f in files if f.endswith('frapA_frap_rois.zip'))
        if not frap.is_frap_file(roi_zip) or set(frap.load_rois(roi_zip)) != set(frap.ROI_NAMES):
            raise AssertionError('FRAP ROI file')
        e = image_entry(items[0], out)
        back = frap.FrapState.from_dict(e['frap'])
        if back.rois['bleach'].to_dict() != items[0].frap.rois['bleach'].to_dict():
            raise AssertionError('FRAP state not kept in the project')
        fp.view.setCurrentIndex(0)
        # drift correction: the ROIs follow a field that moves 0.35, -0.25 px per frame
        drifting = _frap_item('frapD', 0.7, 0.15, seed=3, drift=(0.35, -0.25))
        drifting.group = 'Drift'
        win._add_item(drifting)
        win.file_list.setCurrentRow(win.items.index(drifting))
        app.processEvents()
        if not fp.drift.isChecked():
            raise AssertionError('drift correction should be on by default')
        cd = fp.curve
        last = cd.drift['bleach'][-1]
        if abs(last[0] - 0.35 * 23) > 0.4 or abs(last[1] + 0.25 * 23) > 0.4:
            raise AssertionError(f'FRAP drift found {last}')
        mf_d = cd.summary()['mobile_fraction']
        if abs(mf_d - 0.7) > 0.06:
            raise AssertionError(f'FRAP Mf with drift correction {mf_d}')
        drifting.set_t(drifting.nt - 1)
        win.draw_frap()
        moved = dict((n, xy) for n, xy, _ in fp.rois_for_view())
        dx = moved['bleach'][:, 0].mean() - drifting.frap.rois['bleach'].outline()[:, 0].mean()
        if abs(dx - round(last[0])) > 0.01:
            raise AssertionError(f'FRAP ROI drawn {dx} px from its first-frame place')
        drifting.set_t(0)
        csv_d = frap.write_curve_csv(out / 'frap' / 'frapD_frap.csv', cd)
        if 'bleach_dx_px' not in Path(csv_d).read_text(encoding='utf-8'):
            raise AssertionError('FRAP CSV without the drift columns')
        fp.drift.setChecked(False)
        app.processEvents()
        mf_off = fp.curve.summary()['mobile_fraction']
        if fp.curve.drift or (np.isfinite(mf_off) and abs(mf_off - 0.7) < abs(mf_d - 0.7)):
            raise AssertionError(f'FRAP without drift correction: Mf {mf_off} vs {mf_d}')
        fp.drift.setChecked(True)
        win.tool_actions['frap_tab'].setChecked(False)
        win.set_dirty(False)
        win.close()
        return (f'Mf {s1["mobile_fraction"]:.3f}, t½ {s1["half_time_s"]:.2f} s, group Mf {mf:.3f}, '
                f'drift {np.hypot(*last):.1f} px: Mf {mf_d:.3f} (uncorrected {mf_off:.3f})')

    def batch_step():
        import json

        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from . import batch
        from .app import MainWindow

        app = QApplication.instance() or QApplication([sys.argv[0]])
        win = MainWindow()
        win.show()
        items = [_synthetic_item() for _ in range(3)]
        for k, (it, g) in enumerate(zip(items, ('A', 'A', 'B'))):
            it.label, it.group = f'batch{k}', g
            win._add_item(it)
        win.file_list.setCurrentRow(0)
        app.processEvents()
        # the setup dialog: groups and analyses as check boxes
        dlg = batch.BatchDialog(win)
        if dlg.groups() != ['A', 'B'] or 'cells' not in dlg.steps():
            raise AssertionError(f'batch dialog defaults: {dlg.groups()}, {dlg.steps()}')
        dlg.group_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        for k in ('particles', 'particle_measure', 'coloc'):
            dlg.step_boxes[k].setChecked(True)
        dlg._accept()
        st = win.batch
        if st.groups != ['A'] or st.steps != ['cells', 'particles', 'roi_measure',
                                              'particle_measure', 'coloc']:
            raise AssertionError(f'batch choice: {st.groups}, {st.steps}')
        win.run_batch()
        app.processEvents()
        if st.images != ['batch0', 'batch1'] or items[2].cells is not None:
            raise AssertionError(f'batch ran on {st.images}, group B cells {items[2].cells}')
        for it in items[:2]:
            r = st.results.get(it.label, {})
            if it.cells is None or len(it.cells) != 3 or not r.get('roi_measure') \
                    or r.get('particles') is None or not it.coloc:
                raise AssertionError(f'batch results of {it.label}: {r}, coloc {it.coloc and len(it.coloc)}')
        if st.errors:
            raise AssertionError(f'batch errors: {st.errors}')
        res = win.batch_win
        if res is None or res.table.rowCount() != len(win.items) or res.windowTitle() != '측정 현황 · 일괄 분석':
            raise AssertionError('batch results window')
        # fix one image (drop a cell), measure again: the edit is kept
        before = st.results['batch1']['roi_measure']
        items[1].cells.delete(items[1].cells.ids()[0])
        res.open_cell(1, 2)
        if win.current is not items[1] or not win.tab_current('roi_tab'):
            raise AssertionError('double-click did not open the image in its tab')
        res.remeasure()
        if len(items[1].cells) != 2 or st.results['batch1']['roi_measure'] >= before:
            raise AssertionError(f're-measure: {len(items[1].cells)} cells, '
                                 f"{st.results['batch1']['roi_measure']} vs {before} rows")
        # only the batch results and settings
        files = win.save_batch_results(out / 'batch')
        names = {Path(f).name for f in files}
        need = {'batch_summary.csv', 'batch_settings.json', 'cell_rois.csv', 'coloc2.csv',
                f'{win.roi_panel.measure.suffix}.csv', f'{win.particle_panel.measure.suffix}.csv'}
        if not need <= names or any('batch2' in n for n in names):
            raise AssertionError(f'batch save: {sorted(names)}')
        # settings file: steps, groups and tab settings come back
        win.particle_panel.min_px.setValue(win.particle_panel.min_px.value() + 3)
        want = win.particle_panel.min_px.value()
        batch.save_settings(win, out / 'batch' / 'pipeline.json')
        win.particle_panel.min_px.setValue(want - 2)
        st.steps = ['cells']
        win.import_paths([out / 'batch' / 'pipeline.json'])
        if win.batch.steps[-1] != 'coloc' or win.particle_panel.min_px.value() != want:
            raise AssertionError('batch settings file not applied')
        # a project's settings (pipeline) only: images and results stay
        proj = out / 'batch' / 'batch.cyproj'
        win.write_project_to(proj)
        if json.loads(Path(out / 'batch' / 'batch_settings.json').read_text(
                encoding='utf-8'))['format'] != batch.FORMAT:
            raise AssertionError('batch_settings.json format')
        win.batch.steps = ['frap']
        win.particle_panel.min_px.setValue(want - 1)
        if not win.open_project(proj, settings_only=True):
            raise AssertionError('settings-only project open')
        if len(win.items) != 3 or win.batch.steps[-1] != 'coloc' \
                or win.particle_panel.min_px.value() != want or len(items[1].cells) != 2:
            raise AssertionError('settings-only open changed images or missed settings')
        from .project import read_project
        if batch.BatchState.from_dict(read_project(proj)[0].get('batch')).images != ['batch0', 'batch1']:
            raise AssertionError('batch state not kept in the project')
        win.batch_win and win.batch_win.close()
        win.set_dirty(False)
        win.close()
        return f'{len(st.images)} images, {len(files)} files'

    def graph_step():
        from matplotlib.backend_bases import MouseEvent
        from PySide6.QtWidgets import QApplication

        from . import graph as G
        from .app import MainWindow

        app = QApplication.instance() or QApplication([sys.argv[0]])
        win = MainWindow()
        win.show()
        items = [_frap_item('graphA', 0.7, 0.15, file_roi=True), _frap_item('graphB', 0.6, 0.2, seed=1),
                 _frap_item('graphC', 0.8, 0.1, seed=2)]
        for it, g in zip(items, ('WT', 'WT', 'KO')):
            it.group = g
            win._add_item(it)
        win.file_list.setCurrentRow(0)
        app.processEvents()
        win.tool_actions['frap_tab'].setChecked(True)
        app.processEvents()
        # opens with the tab's graph: the recovery curve from the bleach on and its fit
        gw = win.open_graph('frap')
        app.processEvents()
        tabs = gw.tables()
        rec = tabs['회복 곡선']
        shown = int(sum(1 for v in rec.values('shown') if v == 1))
        pt = G.plotted_table(gw.spec, tabs, only={0})
        if gw.art.get('ax') is None or len(pt.rows) != shown or '피팅 곡선' not in tabs:
            raise AssertionError(f'FRAP graph: {len(pt.rows)} points, {shown} shown, {list(tabs)}')
        if gw.split.sizes()[0] < 2 * gw.split.sizes()[1]:
            raise AssertionError(f'graph / table split {gw.split.sizes()}')
        # legend above in a band of its own: a long name wraps, the plot keeps its width (v0.77)
        long = 'a very long FRAP image name, pH 7.5, 150 mM NaCl, 5 % PEG_0001_LSM ' * 2
        old_label = gw.spec.series[0].label
        gw.spec.series[0].label = long
        for loc, space in (('above', 0), ('right', 0), ('right', 40)):
            gw.spec.legend_loc, gw.spec.legend_space = loc, space
            gw.render()
            w = gw.art['ax'].get_position().width
            lim = 0.6 if loc == 'above' else 1 - (space or G.LEGEND_RIGHT_AUTO) / 100 - 0.2
            if w < lim:
                raise AssertionError(f'legend {loc} {space} squeezes the plot: width {w:.2f}')
        gw.spec.series[0].label, gw.spec.legend_loc, gw.spec.legend_space = old_label, 'above', 0
        gw.render()
        # every chart type draws
        for chart in G.CHARTS:
            gw.chart.setCurrentIndex(gw.chart.findData(chart))
            gw.render()
            if gw.spec.chart != chart or gw.art.get('ax') is None:
                raise AssertionError(f'chart {chart} not drawn')
        gw.chart.setCurrentIndex(gw.chart.findData('xy'))
        # tick spacing set by hand; 자동 shows the spacing in use
        gw.spec.y.auto_step, gw.spec.y.step = False, 25.0
        gw.render()
        locs = gw.art['ax'].yaxis.get_majorticklocs()
        if not np.allclose(np.diff(locs), 25):
            raise AssertionError(f'y ticks {locs}')
        gw.spec.x.auto_step = True
        gw.render()
        if not np.isfinite(gw.range_edits['x'][3].value()):
            raise AssertionError('automatic tick spacing not shown')
        # series style from the editor widgets
        gw._series_i = 0
        gw.spec.series[0].color = '#ff0000'
        gw.sync()
        if gw.findChildren(type(gw.range_edits['x'][0]))[0] is None:
            raise AssertionError('no fields')
        # text box and legend dragged on the graph
        gw.add_text(0.5, 0.5, 'n = 3')
        gw.render()
        app.processEvents()
        gw.canvas.draw()

        def drag(artist):
            bb = artist.get_window_extent()
            x, y = (bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2
            gw._press(MouseEvent('button_press_event', gw.canvas, x, y, button=1))
            gw._motion(MouseEvent('motion_notify_event', gw.canvas, x + 30, y - 20, button=1))
            gw._release(MouseEvent('button_release_event', gw.canvas, x + 30, y - 20, button=1))

        drag(gw.art['texts'][0])
        tb = gw.spec.texts[0]
        if not (tb.x > 0.5 and tb.y < 0.5):
            raise AssertionError(f'text box not moved: {tb}')
        gw.canvas.draw()
        drag(gw.art['legend'])
        if gw.spec.legend_loc != 'custom':
            raise AssertionError('legend not moved')
        # exports: image, plotted data, every table, settings round trip
        gdir = out / 'graph'
        files = [gw.save_image(str(gdir / 'frap_graph.png')), gw.save_image(str(gdir / 'frap_graph.svg')),
                 gw.export_plotted(path=str(gdir / 'frap_plotted.csv'))]
        files += gw.export_all(str(gdir))
        js = gw.save_settings(str(gdir / 'frap_graph.json'))
        if not all(f and Path(f).stat().st_size for f in files + [js]):
            raise AssertionError(f'graph exports: {files}')
        before = gw.spec.to_dict()
        gw.reset_spec()
        gw.load_settings(path=js)
        if gw.spec.to_dict() != before:
            raise AssertionError('graph settings JSON round trip')
        # group means: one series per group with error bars
        fp = win.frap_panel
        fp.view.setCurrentIndex(fp.view.findData('groups'))
        app.processEvents()
        gw = win.open_graph('frap')
        means = [s for s in gw.spec.series if s.table == '그룹 평균']
        if [s.equals for s in means] != ['WT', 'KO'] or not all(s.err for s in means):
            raise AssertionError(f'FRAP group graph series: {[(s.equals, s.err) for s in means]}')
        fp.view.setCurrentIndex(fp.view.findData('curve'))
        # line profile and a measurement table
        win.set_view_mode('line')
        win.profile_panel.set_line((10, 10, 60, 40))
        app.processEvents()
        pw = win.open_graph('profile')
        if pw is None or len(pw.spec.series) != len(items[0].channels):
            raise AssertionError('line profile graph')
        rows = [{'group': g, 'image': f'i{k}', 'roi': f'cell{k}', 'C0_Mean': float(k)}
                for k, g in enumerate(['A', 'A', 'B', 'B'])]
        md = G.measure_graph(rows, 'm', 'm')
        summ = G.summary_table(md.spec, {t.name: t for t in md.tables})
        if md.spec.chart != 'bar' or [r[2] for r in summ.rows] != [2, 2] or summ.rows[1][3] != 2.5:
            raise AssertionError(f'measure graph summary {summ.rows}')
        G.save_figure(gdir / 'measure.png', md.spec, md.tables)
        # every object on the graph can be moved and resized; the preview zooms
        ow = win.open_graph('frap')
        ow.reset_spec()
        ow.spec.title = 'FRAP'
        ow.sync()
        ow.render()

        def mouse(kind, x, y):
            ev = MouseEvent(kind, ow.canvas, x, y, button=1)
            {'button_press_event': ow._press, 'motion_notify_event': ow._motion,
             'button_release_event': ow._release}[kind](ev)

        def drag_px(x, y, dx, dy):
            mouse('button_press_event', x, y)
            mouse('motion_notify_event', x + dx, y + dy)
            mouse('button_release_event', x + dx, y + dy)

        bb = ow.art['ax'].bbox
        drag_px((bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2, 20, 10)
        if ow.spec.plot_auto or ow.sel != ('plot', None):
            raise AssertionError('plot area not selected / moved')
        x0, w0 = ow.spec.plot_x, ow.spec.plot_w
        bb = ow.art['ax'].bbox
        drag_px(bb.x1, bb.y0, 30, -10)  # the resize handle
        if not ow.spec.plot_w > w0 + 0.01 or abs(ow.spec.plot_x - x0) > 1e-9:
            raise AssertionError(f'plot area not resized {w0} -> {ow.spec.plot_w}')
        for kind in ('xlabel', 'ylabel', 'title'):
            b = ow.art[kind].get_window_extent(ow.canvas.get_renderer())
            drag_px((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2, 12, 8)
            if getattr(ow.spec, f'{kind}_auto'):
                raise AssertionError(f'{kind} not moved')
        size0 = ow.spec.title_font.size
        b = ow.art['title'].get_window_extent(ow.canvas.get_renderer())
        drag_px((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2, 0, 0)  # select
        drag_px(b.x1, b.y0, 40, 0)
        if not ow.spec.title_font.size > size0:
            raise AssertionError('title not resized')
        ow.auto_layout()
        if not (ow.spec.plot_auto and ow.spec.title_auto and ow.spec.xlabel_auto):
            raise AssertionError('auto layout')
        w1 = ow.canvas.width()
        ow.zoom_by(2.0)
        if not ow.canvas.width() > 1.8 * w1:
            raise AssertionError(f'zoom {w1} -> {ow.canvas.width()}')
        ow.zoom_fit()
        if abs(ow.canvas.width() - w1) > 2:
            raise AssertionError('zoom fit')
        # axis unit and value scale (s -> min)
        xmax = float(np.nanmax(G.xy_parts(ow.spec.series[0], ow.tables())[0]['x']))
        ow.spec.x.unit, ow.spec.x.scale = 'min', 1 / 60
        ow.render()
        if '(min)' not in ow.art['ax'].get_xlabel() or ow.art['ax'].get_xlim()[1] > xmax / 60 * 1.3:
            raise AssertionError(f'axis unit / scale {ow.art["ax"].get_xlabel()} {ow.art["ax"].get_xlim()}')
        ow.spec.x.unit, ow.spec.x.scale = '', 1.0
        ow.render()
        if ow.art['ax'].get_xlim()[1] < xmax:
            raise AssertionError('manual range not converted back with the scale')
        ow.spec.x.auto_range, ow.spec.x.lo, ow.spec.x.hi = False, 0.0, 10.0
        ow.render()
        if ow.art['ax'].get_xlim() != (0.0, 10.0):
            raise AssertionError('axis min / max')
        ow.reset_spec()
        # data from other analyses and CSV files, also in a blank window
        n0 = len(ow.spec.series)
        added = ow.import_source('profile')
        if not added or len(ow.spec.series) != n0 + 1 or ow.spec.series[-1].table != added[0].name:
            raise AssertionError('import from another analysis')
        csvp = gdir / 'free.csv'
        csvp.write_text('t,value,kind\n0,1.5,a\n1,2.5,a\n2,3.0,b\n', encoding='utf-8')
        bw = win.open_blank_graph()
        bw.render()
        bt = bw.import_csv(str(csvp))
        if not bt or bw.spec.series[-1].x != 't' or bw.spec.series[-1].y != 'value' or bw.art.get('ax') is None:
            raise AssertionError('CSV import')
        bw.import_source('frap')
        if len(bw.tables()) < 2:
            raise AssertionError('blank window import')
        key = bw.key
        st = bw.state()
        tables0, nseries0 = set(bw.tables()), len(bw.spec.series)
        gw = win.graph_win  # one window: every graph is a document in its sidebar
        if gw is not ow or gw.doc_for('frap') is None or gw.doc_for(key) is None:
            raise AssertionError('graphs not documents of one window')
        gw.remove_doc(gw.doc_for(key))
        win._apply_project_settings({'graphs': {key: st}})
        rd = gw.doc_for(key)
        if rd is None or set(rd.tables()) != tables0 or len(rd.spec.series) != nseries0:
            raise AssertionError('blank graph not restored')
        # 새 그래프 (owner request 2026-11-09): 종류 → 축 배치 → 그룹, X / Y as 범주 or 값,
        # several Y columns, groups left out and ordered, significance brackets
        from PySide6.QtCore import Qt
        from .graph_editors import STATS_DEFAULTS
        from .settings import view_settings
        view_settings.set_defaults('stats', {'display': 'both', 'bracket': 'line'})
        rng = np.random.default_rng(3)
        lines = ['group,image,a,b']
        for g, mu in (('Ctrl', 10.0), ('KO', 14.0), ('Drug', 10.3)):
            lines += [f'{g},i{k % 3},{rng.normal(mu, 1.5):.4f},{rng.normal(mu * 2, 1.5):.4f}' for k in range(10)]
        cp = gdir / 'groups.csv'
        cp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        wz = gw.start_wizard_csv(str(cp), run=False)
        m = wz.spec.mapping
        if not (m.x == 'group' and m.x_cat and m.ys == ['a'] and wz.spec.chart == 'strip'):
            raise AssertionError(f'wizard guess {m} {wz.spec.chart}')
        wz._kind('bar')
        wz.go(2)  # 표 가져오기 (0) → 종류 (1) → 축 배치 (2) → 그룹 (3)
        wz.mapping._add_y()
        wz.go(3)
        wz.groups.refresh()
        it = wz.groups.tree.topLevelItem(2)  # Drug: left out
        it.setCheckState(0, Qt.CheckState.Unchecked)
        if wz.spec.cat_hidden != ['Drug'] or len(wz.spec.series) != 2:
            raise AssertionError(f'wizard groups {wz.spec.cat_hidden} {[s.y for s in wz.spec.series]}')
        nd = wz.finish()
        if nd is None or gw.doc is not nd or nd.spec.stats.display != 'both' or nd.spec.stats.bracket != 'line':
            raise AssertionError('wizard graph / stats defaults from Preferences')
        cats = [r[1] for r in G.plotted_table(gw.spec, gw.tables()).rows]
        if 'Drug' in cats or set(cats) != {'Ctrl', 'KO'}:
            raise AssertionError(f'hidden group drawn {set(cats)}')
        gw.spec.cat_hidden, gw.spec.cat_order = [], ['KO', 'Ctrl', 'Drug']
        gw._data_changed()
        if G.categories(gw.spec, gw.tables()) != ['KO', 'Ctrl', 'Drug']:
            raise AssertionError('group order')
        # X 값 / Y 범주: the axes swap (horizontal categories)
        gw.mapping_ed._role('x', False)
        app.processEvents()
        if not gw.spec.horizontal or gw.spec.mapping.ys != ['group']:
            raise AssertionError(f'axes not swapped {gw.spec.mapping}')
        gw.mapping_ed._role('x', True)
        app.processEvents()
        gw.spec.stats.on, gw.spec.stats.series = True, 'a'
        gw.render()
        res = gw.art.get('stats')
        if res is None or res.method != 'anova_tukey' or len(res.pairs) != 3:
            raise AssertionError(f'stats {res}')
        p = {(x, y): q for x, y, q in res.pairs}
        if not (p[('KO', 'Ctrl')] < 0.001 and p[('Ctrl', 'Drug')] > 0.05):
            raise AssertionError(f'stats p {p}')
        marks = [t.get_text() for t in gw.art['ax'].texts if t.get_gid() == 'stats']
        if len(marks) != 3 or not any('****' in t or '***' in t for t in marks):
            raise AssertionError(f'stats marks {marks}')
        gw.spec.stats.method, gw.spec.stats.pairs_mode, gw.spec.stats.ref = 'mwu', 'ref', 'Ctrl'
        gw.spec.stats.tail = 'greater'
        gw.render()
        if [(a, b) for a, b, _p in gw.art['stats'].pairs] != [('Ctrl', 'KO'), ('Ctrl', 'Drug')]:
            raise AssertionError(f'reference pairs {gw.art["stats"].pairs}')
        sd = gw.open_stats(run=False)
        if sd is None or sd.editor.diag.rowCount() != 3 or not sd.editor.cap.toPlainText():
            raise AssertionError('stats window')
        sd.close()
        gw.stats_ed.refresh()
        st_back = G.GraphSpec.from_dict(gw.spec.to_dict())
        if st_back.stats.ref != 'Ctrl' or st_back.mapping.ys != gw.spec.mapping.ys:
            raise AssertionError('stats / mapping not saved')
        view_settings.set_defaults('stats', None)
        if STATS_DEFAULTS['display'] != 'stars':
            raise AssertionError('stats defaults')
        gw.remove_doc(nd)
        # one source chip per tool; tools without results are greyed out
        chips = getattr(gw, 'chips', None)
        if chips:
            dis = [c for c in chips.values() if not c.isEnabled()]
            if dis and not dis[0].toolTip():
                raise AssertionError('disabled source chip without a hint')
        gw.remove_doc(gw.doc_for('frap'))
        # graph settings are saved in the project and used when the window opens again
        from .project import read_project
        fw = win.open_graph('frap')  # the tab shows the recovery curve again
        fw.spec.title = 'saved in project'
        proj = gdir / 'graph.cyproj'
        win.write_project_to(proj)
        gw.remove_doc(gw.doc_for('frap'))
        win._apply_project_settings(read_project(proj)[0])
        fw = win.open_graph('frap')
        if fw.spec.title != 'saved in project':
            raise AssertionError('graph settings not restored from the project')
        gw.close()
        win.set_dirty(False)
        win.close()
        return f'{len(files) + 1} files, {len(G.CHARTS)} chart types'

    def export_crop_figure_step():
        """v0.59: 파일 › 내보내기 (one window for every export), crop ROI
        copy / paste / 수정 / 점 편집 (polygon crops), the Figure window's
        figures sidebar and table editing (＋, ×, dragged titles)."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication

        from .app import MainWindow
        from .crops import polys_of
        from .export_dialog import ExportDialog
        app = QApplication.instance() or QApplication([sys.argv[0]])
        win = MainWindow()
        for _ in range(2):
            win._add_item(_synthetic_item())
        win.file_list.setCurrentRow(0)
        app.processEvents()
        it = win.current
        # crops: a rectangle, a polygon (bbox = its rectangle), copy / paste
        it.crops.clear()
        it.crop_polys = []
        it.add_crop(2, 2, 22, 18)
        poly = [(30, 5), (50, 8), (44, 30)]
        it.add_crop_poly(poly)
        if tuple(it.crops[1]) != (30, 5, 50, 30) or polys_of(it)[1] is None:
            raise AssertionError(f'polygon crop bbox {it.crops[1]}')
        win._refresh_crop_list(select=1, current=True)
        win._crop_sel = 1
        win.copy_crop()
        win.paste_crop()
        if len(it.crops) != 3 or polys_of(it)[2] != polys_of(it)[1]:
            raise AssertionError('crop paste')
        win._crop_sel = 2
        win.edit_crop('points')
        if win.canvas.crop_menu_enabled is False or len(win.canvas._handle_points()) != 3:
            raise AssertionError(f'점 편집 handles {len(win.canvas._handle_points())}')
        win._crop_points(2, [(30, 5), (50, 8), (52, 20), (44, 30)])
        if len(polys_of(it)[2]) != 4 or it.crops[2][2] != 52:
            raise AssertionError(f'점 편집 {polys_of(it)[2]} {it.crops[2]}')
        win._crop_sel = 0
        win.edit_crop('resize')
        if len(win.canvas._handle_points()) != 8:
            raise AssertionError('수정: 8 handles')
        win._crop_resized(0, 2, 2, 26, 20)
        if tuple(it.crops[0]) != (2, 2, 26, 20):
            raise AssertionError(f'crop resize {it.crops[0]}')
        win.edit_crop(None)
        # menus: 그래프 and Figure at the top, no export items left in Tool
        menus = [a.text() for a in win.menuBar().actions()]
        tool_items = [a.text() for g in (a.menu() for a in win.tool_menu.actions() if a.menu())
                      for m in (b.menu() for b in g.actions() if b.menu()) for a in m.actions()]
        if menus != ['파일', 'Tool', 'View', '그래프', 'Figure'] or any(
                '내보내기' in t or '그래프 편집 창' in t for t in tool_items):
            raise AssertionError(f'menus {menus} / Tool items {tool_items}')
        # the export window: images, crops (polygon outside = 0), ROIs, info, project
        dlg = ExportDialog(win)
        exp = out / 'export_window'
        dlg.dest.setText(str(exp))
        dlg.target.setCurrentIndex(dlg.target.findData('all'))
        for k, row in dlg.items.items():
            row.setCheckState(0, Qt.CheckState.Checked if k in ('image', 'crop', 'info', 'project')
                              else Qt.CheckState.Unchecked)
        dlg.per_image.setChecked(True)
        res = dlg.run(ask=False)
        dlg.deleteLater()
        names = [Path(f).name for f in res.files]
        if res.errors or not res.files or not any('crop' in n for n in names) \
                or not any(n.endswith('.cyproj') for n in names):
            raise AssertionError(f'export window: {names} {res.errors}')
        # Figure window: several figures, table ＋ / × / dragged titles
        win.open_figure()
        fw = win.figure_win
        fw.src_combo.setCurrentIndex(1)
        app.processEvents()
        fw.fill_row()
        nc = fw.spec.ncols
        if fw.table.columnCount() != nc + 1 or fw.table.rowCount() != fw.spec.nrows + 1:
            raise AssertionError('no ＋ row / column')
        fw.add_at_end('row')
        fw.add_at_end('col')
        if fw.spec.nrows != 2 or fw.spec.ncols != nc + 1:
            raise AssertionError('＋ did not add a row / column')
        h = fw.table.horizontalHeader()
        if h._on_x(h.x_center(0).toPoint()) != 0:
            raise AssertionError('× beside the column title')
        fw.spec.rows[1].text = 'second'
        fw.move_label('row', 1, 0)
        if fw.spec.rows[0].text != 'second':
            raise AssertionError('dragged row title did not move the row')
        fw._remove('col', nc)
        if fw.spec.ncols != nc:
            raise AssertionError('column not removed')
        first = fw.spec
        fw.rename_figure(0, 'A')
        dup = fw.duplicate_figure()
        if fw.spec is not dup or dup.nrows != first.nrows or dup.cells[1][0].item is not first.cells[1][0].item:
            raise AssertionError('Figure duplicate')
        fw.new_figure('C')
        if fw.figure_names() != ['A', 'A (복제)', 'C'] or fw.spec.nrows != 1:
            raise AssertionError(f'figures {fw.figure_names()}')
        fw.show_figure(0)
        if fw.spec is not first or fw.table.rowCount() != first.nrows + 1:
            raise AssertionError('switching figures')
        saved = fw.export_all(out / 'figures')
        if len(saved) != 3 or not all(p.stat().st_size for p in saved):
            raise AssertionError(f'모든 Figure 저장 {saved}')
        proj = out / 'figures.cyproj'
        win.write_project_to(proj)
        from .project import read_project
        data = read_project(proj)[0]
        if [f['name'] for f in data.get('figures', [])] != ['A', 'A (복제)', 'C']:
            raise AssertionError('figures not in the project')
        fw.remove_figure(2)
        if fw.figure_names() != ['A', 'A (복제)']:
            raise AssertionError('Figure remove')
        fw.close()
        win.set_dirty(False)
        win.close()
        return f'{len(res.files)} files exported, 3 figures'

    step('readers import', readers)
    step('HDF5 non-ASCII path', hdf5_unicode_path)
    step('TIFF export', tiff_export)
    step('time-series export', time_series_export)
    step('MP4 (odd frame size)', mp4_odd_size)
    step('line profile', line_profile_step)
    step('cell ROIs + RoiSet.zip', cell_rois)
    step('cell size range + manual threshold', cell_size_range)
    step('Coloc 2 per cell ROI', coloc2)
    step('intensity + particle ROIs', intensity)
    step('image ID in exports + pairing', image_id_pairing)
    step('same-name images, separate folders', same_name_export)
    step('figure export', figure)
    step('lazy TCF planes', lazy_tcf)
    step('time-series read-ahead', read_ahead)
    step('Z-stack projections', projections)
    step('bleach ROIs + image info', bleach_info)
    step('FRAP measurement', frap_step)
    step('batch analysis', batch_step)
    step('graph editor', graph_step)
    step('main window', window)
    step('preferences', preferences_step)
    step('design system', design_system)
    step('export window + crop edit + figures', export_crop_figure_step)
    from . import selftest2
    for name, fn in selftest2.STEPS:
        step(name, lambda fn=fn: fn(out))

    text = '\n'.join(log) + f'\n\n{"PASSED" if ok else "FAILED"}\n'
    (out / 'selftest.log').write_text(text, encoding='utf-8')
    if sys.stdout is not None:
        print(text)
    return 0 if ok else 1


if __name__ == '__main__':
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else 'selftest-out'))
