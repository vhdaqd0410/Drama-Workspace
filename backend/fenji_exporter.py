# -*- coding: utf-8 -*-
"""
分集导出到 Excel 模板 —— 从独立分集程序搬过来的 openpyxl 核心逻辑。
被 enhanced_routes.py 的 /api/fenji/export_excel 路由调用。
"""
import os as _os
import re
from copy import copy
import io as _io
import threading as _threading
import datetime as _dt
import logging as _logging

import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill

from fenji_parser import add_checked_range

_logger = _logging.getLogger(__name__)

# ======== 美化样式配置（与分集程序保持一致） ========
HEADER_FILL = "DDEBF7"
HEADER_FONT = "1F4E79"
TITLE_FONT_SIZE = 16
HEADER_FONT_SIZE = 12
BODY_FONT_SIZE = 11
DONE_FILL = "E2EFDA"
DONE_FONT = "006100"

THIN_GRAY = Side(style='thin', color='BFBFBF')
BORDER_ALL = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)

COL_WIDTHS = {'A': 32, 'B': 52, 'C': 26, 'D': 18, 'E': 12, 'F': 12}


_workbook_lock = _threading.Lock()


def _replace_workbook(path, contents, original):
    # 同目录写完再替换。打开或等待确认期间若别人已保存，要求重新载入。
    import tempfile
    with tempfile.NamedTemporaryFile(dir=_os.path.dirname(_os.path.abspath(path)),
                                     suffix='.tmp', delete=False) as temp:
        stage = temp.name
    try:
        with open(stage, 'wb') as f:
            f.write(contents)
            f.flush()
            _os.fsync(f.fileno())
        with _workbook_lock:
            if original is None:
                if _os.path.exists(path):
                    raise ValueError('目标文件刚刚被创建，请重新载入')
            else:
                with open(path, 'rb') as src:
                    if src.read() != original:
                        raise ValueError('目标文件已更新，请重新载入后再追加')
            _os.replace(stage, path)
    finally:
        if _os.path.exists(stage):
            _os.unlink(stage)


def _clean_text(value):
    if not isinstance(value, str):
        return value
    return ''.join(c for c in value if ord(c) >= 32 or c in '\n\t')


def ordered_assignments(rows):
    """只规范本次写入的分集，按每人最早集号排人并保留各段。"""
    def first(part):
        return int(part.partition('-')[0])

    seen, by_person = {}, {}
    for row in rows or ():
        person = row.get('person')
        ranges = add_checked_range(seen, person, row.get('range'))
        by_person.setdefault(person.strip(), []).extend(ranges.split(','))
    if not by_person:
        raise ValueError("分集不能为空")
    for parts in by_person.values():
        parts.sort(key=first)
    people = sorted(by_person, key=lambda p: first(by_person[p][0]))
    return [{'person': p, 'range': ','.join(by_person[p])} for p in people]


def _is_assignment(value):
    return bool(re.search(r"[:：]\s*\d", str(value or '')))


def _append_project(ws, project_name, path, assign_list, time_text, status_text):
    # 未合并的单人项目也占一行，不能只找最后一个合并区域。
    start_row = ws.max_row + 1
    end_row = start_row + len(assign_list) - 1
    for col in (1, 2, 4, 5):
        ws.merge_cells(start_row=start_row, end_row=end_row, start_column=col, end_column=col)
    ws.cell(row=start_row, column=1, value=_clean_text(project_name))
    ws.cell(row=start_row, column=2, value=_clean_text(path))
    ws.cell(row=start_row, column=4, value=_clean_text(time_text) if time_text else None)
    ws.cell(row=start_row, column=5, value=_clean_text(status_text) if status_text else None)
    _write_assignments(ws, start_row, end_row, assign_list)
    _beautify(ws, start_row, end_row)


def _beautify(ws, blk_start, blk_end):
    # 仅在首个项目写入时初始化标题格式，不改其他项目的手动格式。
    if blk_start <= 3 and not any(_is_assignment(ws.cell(r, 3).value) for r in range(1, blk_start)):
        title_cell = ws.cell(row=1, column=1)
        title_cell.font = Font(name='微软雅黑', size=TITLE_FONT_SIZE, bold=True, color='FFFFFF')
        title_cell.fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
        title_cell.alignment = Alignment(horizontal='center', vertical='center')
        for col in range(1, 7):
            for r in range(1, 3):
                ws.cell(row=r, column=col).border = BORDER_ALL

        for col_letter, width in COL_WIDTHS.items():
            ws.column_dimensions[col_letter].width = width

    for col in (1, 2, 4, 5):
        cell = ws.cell(row=blk_start, column=col)
        cell.font = Font(name='微软雅黑', size=HEADER_FONT_SIZE, bold=True, color=HEADER_FONT)
        cell.fill = PatternFill(start_color=HEADER_FILL, end_color=HEADER_FILL, fill_type='solid')
        cell.alignment = CENTER
        cell.border = BORDER_ALL
    for r in range(blk_start, blk_end + 1):
        ws.row_dimensions[r].height = 22
        cell_c = ws.cell(row=r, column=3)
        cell_c.font = Font(name='微软雅黑', size=BODY_FONT_SIZE)
        cell_c.alignment = CENTER
        cell_c.border = BORDER_ALL
        for col in (1, 2, 4, 5):
            cell = ws.cell(row=r, column=col)
            cell.border = BORDER_ALL
            cell.alignment = CENTER
            if r != blk_start:
                cell.fill = PatternFill(start_color=HEADER_FILL, end_color=HEADER_FILL, fill_type='solid')
    e_val = ws.cell(row=blk_start, column=5).value
    if e_val and '已分集' in str(e_val):
        for r in range(blk_start, blk_end + 1):
            cell = ws.cell(row=r, column=5)
            cell.font = Font(name='微软雅黑', size=HEADER_FONT_SIZE, bold=True, color=DONE_FONT)
            cell.fill = PatternFill(start_color=DONE_FILL, end_color=DONE_FILL, fill_type='solid')


def _as_bytes(wb):
    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_from_template(tpl_bytes, project_name, path, assign_list,
                         time_text='', status_text='已分集'):
    """
    核心函数：给定模板 bytes + 分集参数，返回新文件 bytes。
    assign_list: [{"person": "张三", "range": "1-25"}, ...]
    """
    wb = openpyxl.load_workbook(_io.BytesIO(tpl_bytes))
    ws = wb[wb.sheetnames[0]]

    _append_project(ws, project_name, path, ordered_assignments(assign_list), time_text, status_text)
    return _as_bytes(wb)


def backup_template(tpl_bytes, original_name, backup_dir):
    """把原始模板备份到指定目录，返回备份文件名。"""
    _os.makedirs(backup_dir, exist_ok=True)
    base = _os.path.splitext(original_name)[0] if original_name else '模板'
    ts = _dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    bak_name = f'{base}_备份_{ts}.xlsx'
    bak_path = _os.path.join(backup_dir, bak_name)
    with open(bak_path, 'wb') as f:
        f.write(tpl_bytes)
    return bak_name, bak_path


def list_templates(tpl_dir):
    """列出模板目录下所有 .xlsx 文件。"""
    if not _os.path.isdir(tpl_dir):
        return []
    return [f for f in _os.listdir(tpl_dir)
            if f.lower().endswith(('.xlsx', '.xlsm')) and not f.startswith('~$')]


def _find_project(ws, name):
    """合并块以 A 列边界为准，未合并的旧表只取连续分集行。"""
    if not name or not name.strip():
        raise ValueError("缺少项目名称")
    last = ws.max_row
    for row in range(1, last + 1):
        if str(ws.cell(row, 1).value or '').strip() != name:
            continue
        for rng in ws.merged_cells.ranges:
            if rng.min_col == rng.max_col == 1 and rng.min_row == row:
                return row, rng.max_row
        end = row
        while end < last and not ws.cell(end + 1, 1).value and _is_assignment(ws.cell(end + 1, 3).value):
            end += 1
        return row, end
    return None


def _resize_project(ws, start, end, count):
    """调整目标项目的行数。openpyxl 插删行不会自动平移后续合并区域和行高。"""
    new_end = start + count - 1
    delta = new_end - end
    if not delta:
        return end
    if delta < 0:
        # 尾行有额外数据时保留这些行，只清空多余的分集文本。
        for row in ws.iter_rows(min_row=new_end + 1, max_row=end):
            if any(c.comment or c.hyperlink or (c.column != 3 and c.value is not None) for c in row):
                return end

    headers, following = [], []
    for rng in list(ws.merged_cells.ranges):
        if rng.min_row > end:
            following.append(rng)
        elif (rng.min_row == start and rng.max_row == end and
              rng.min_col == rng.max_col and rng.min_col in (1, 2, 4, 5)):
            headers.append(rng)
        elif rng.max_row > min(end, new_end):
            if delta < 0:
                return end
            raise ValueError("项目边界有跨行合并，请先检查目标表")

    for rng in headers:
        ws.unmerge_cells(str(rng))
    for rng in following:
        ws.merged_cells.remove(rng)
    if delta > 0:
        ws.insert_rows(end + 1, delta)
    else:
        ws.delete_rows(new_end + 1, -delta)
    for rng in following:
        rng.shift(row_shift=delta)
        ws.merged_cells.add(rng)

    # 插删行时超链接仍指向旧单元格坐标，需要跟随原单元格移动。
    for row in ws.iter_rows(min_row=new_end + 1):
        for cell in row:
            if cell.hyperlink:
                cell.hyperlink.ref = cell.coordinate

    dims = ws.row_dimensions
    for index in sorted(list(dims), reverse=delta > 0):
        if index > end:
            dim = dims.pop(index)
            dim.index = index + delta
            dims[dim.index] = dim
        elif index > new_end:
            del dims[index]
    for rng in headers:
        ws.merge_cells(start_row=start, end_row=new_end,
                       start_column=rng.min_col, end_column=rng.max_col)
    for row in range(end + 1, new_end + 1):
        dims[row].height = dims[end].height
        ws.cell(row, 3)._style = copy(ws.cell(end, 3)._style)
    return new_end


def _write_assignments(ws, start, end, rows):
    for row in range(start, end + 1):
        current = ws.cell(row, 3).value
        if current and not _is_assignment(current):
            raise ValueError(f"第 {row} 行含非分集内容，已停止覆盖，请检查目标表")
    end = _resize_project(ws, start, end, len(rows))
    for row in range(start, end + 1):
        item = rows[row - start] if row - start < len(rows) else None
        ws.cell(row, 3).value = _clean_text(f"{item['person']}：{item['range']}") if item else None


def export_upsert(tpl_bytes, project_name, path, assign_list,
                  time_text='', status_text='已分集'):
    """只更新同名项目或追加到末尾，原有项目不参与重新排序。"""
    rows = ordered_assignments(assign_list)
    wb = openpyxl.load_workbook(_io.BytesIO(tpl_bytes))
    ws = wb[wb.sheetnames[0]]
    target = _find_project(ws, project_name)
    if not target:
        _append_project(ws, project_name, path, rows, time_text, status_text)
    else:
        start, end = target
        _write_assignments(ws, start, end, rows)
        ws.cell(start, 2).value = _clean_text(path)
        if time_text:
            ws.cell(start, 4).value = _clean_text(time_text)
        ws.cell(start, 5).value = _clean_text(status_text)
    return _as_bytes(wb), bool(target)


def update_project_assign_in_file(file_path, project_name, assign_list):
    """提成文件仅回写已有项目的分集，保留手填信息，写前核对原文件。"""
    if not file_path or not _os.path.isfile(file_path):
        return False, '目标文件不存在'
    try:
        with open(file_path, 'rb') as f:
            data = f.read()
        wb = openpyxl.load_workbook(_io.BytesIO(data))
        ws = wb[wb.sheetnames[0]]
        target = _find_project(ws, project_name)
        if target is None:
            return False, '项目不在目标文件中'
        _write_assignments(ws, *target, ordered_assignments(assign_list))
        _replace_workbook(file_path, _as_bytes(wb), data)
        return True, 'ok'
    except Exception as e:
        _logger.warning('更新项目文件分集失败(%s): %s', file_path, e)
        return False, str(e)


def assign_dict_to_list(assign):
    """把 {集号: 剪辑师} 转成 [{person, range}]（连续集号合并成 a-b）。

    {1:'A',2:'A',3:'B'} -> [{'person':'A','range':'1-2'},{'person':'B','range':'3'}]
    """
    from collections import defaultdict
    by_editor = defaultdict(list)
    for ep, name in (assign or {}).items():
        key = str(ep).strip()
        if not name or not str(name).strip() or not key.isdecimal() or len(key) > 10:
            continue
        number = int(key)
        if 1 <= number <= 100000:
            by_editor[str(name).strip()].append(number)
    out = []
    for person, eps in sorted(by_editor.items(), key=lambda pair: min(pair[1])):
        eps = sorted(set(eps))
        parts = []
        s = prev = eps[0]
        for e in eps[1:]:
            if e == prev + 1:
                prev = e
            else:
                parts.append(str(s) if s == prev else '%d-%d' % (s, prev))
                s = prev = e
        parts.append(str(s) if s == prev else '%d-%d' % (s, prev))
        out.append({'person': person, 'range': ','.join(parts)})
    return out
