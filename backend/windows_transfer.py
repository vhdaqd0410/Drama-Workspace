"""Windows 资源管理器复制窗口。只提交已预检的文件，完成后由调用者核验内容。"""
import os
import time
from pathlib import Path


def copy_files(pairs, progress=None, *, silent=False):
    """复制源/目标文件对，阻止回调时出现的同名文件，处理系统取消与部分失败。"""
    import pythoncom
    from win32com.shell import shell, shellcon
    from win32com.server.exception import COMException
    from win32com.server.policy import DesignatedWrapPolicy

    pairs = [(Path(src).absolute(), Path(dst).absolute()) for src, dst in pairs]
    done, total = 0, len(pairs)
    failures, current = [], [""]
    last = [0.]
    last_pct = [0]
    def emit(pct, message, force=False):
        now = time.monotonic()
        if progress and (force or now-last[0] > .25):
            last[0] = now
            last_pct[0]=max(last_pct[0],max(0,min(99,int(pct))))
            progress(done,total,last_pct[0],message)

    class Sink(DesignatedWrapPolicy):
        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = ["StartOperations","FinishOperations","PreRenameItem","PostRenameItem",
            "PreMoveItem","PostMoveItem","PreCopyItem","PostCopyItem","PreDeleteItem",
            "PostDeleteItem","PreNewItem","PostNewItem","UpdateProgress","ResetTimer","PauseTimer","ResumeTimer"]

        def __init__(self):self._wrap_(self)
        def StartOperations(self):emit(0, "资源管理器正在复制", True)
        def FinishOperations(self, result):
            if result < 0:failures.append("系统复制失败 (%#x)" % (result & 0xffffffff))
        def PreCopyItem(self, flags, item, folder, new_name):
            src = Path(item.GetDisplayName(shellcon.SIGDN_FILESYSPATH))
            dst = Path(folder.GetDisplayName(shellcon.SIGDN_FILESYSPATH)) / (new_name or src.name)
            current[0] = src.name
            try:
                # 再次检查排队后出现的文件、目录联接，不能在复制中静默覆盖。
                from sync import SyncMixin
                SyncMixin._real_path(dst)
                if dst.exists() or dst.is_symlink():
                    raise FileExistsError("目标在复制前已存在，已停止回传: " + dst.name)
            except (OSError, ValueError) as exc:
                failures.append(str(exc))
                raise COMException(desc=str(exc), hresult=-2147467260)
        def PostCopyItem(self, flags, item, folder, name, result, created):
            nonlocal done
            if result < 0:
                failures.append("复制失败 (%#x): %s" % (result & 0xffffffff, current[0]))
            elif created is not None:
                done += 1
                emit(99*done/max(1,total), "已复制 %d/%d 文件，正在校验" % (done,total), True)
        def UpdateProgress(self, work_total, work_done):
            emit(99*work_done/max(1,work_total), "复制中 · " + current[0])
        def PreRenameItem(self,*args):pass
        def PostRenameItem(self,*args):pass
        def PreMoveItem(self,*args):pass
        def PostMoveItem(self,*args):pass
        def PreDeleteItem(self,*args):pass
        def PostDeleteItem(self,*args):pass
        def PreNewItem(self,*args):pass
        def PostNewItem(self,*args):pass
        def ResetTimer(self):pass
        def PauseTimer(self):pass
        def ResumeTimer(self):pass

    if not pairs:
        return
    pythoncom.CoInitialize()
    op = sink = None
    cookie = None
    try:
        op = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None,
                                       pythoncom.CLSCTX_ALL, shell.IID_IFileOperation)
        flags = shellcon.FOF_NOCONFIRMMKDIR | shellcon.FOF_NOCOPYSECURITYATTRIBS | shellcon.FOFX_EARLYFAILURE
        if silent:flags |= shellcon.FOF_SILENT | shellcon.FOF_NOERRORUI
        op.SetOperationFlags(flags)
        try:
            op.SetProgressMessage("视频工作台 · 回传文件")
        except pythoncom.com_error as exc:
            if exc.hresult != -2147467263:
                raise
        sink = pythoncom.WrapObject(Sink(), shell.IID_IFileOperationProgressSink)
        cookie = op.Advise(sink)
        for src, dst in pairs:
            if dst.exists() or dst.is_symlink():
                raise FileExistsError("目标已存在，未开始复制: " + dst.name)
            folder = shell.SHCreateItemFromParsingName(str(dst.parent), None, shell.IID_IShellItem)
            item = shell.SHCreateItemFromParsingName(str(src), None, shell.IID_IShellItem)
            op.CopyItem(item, folder, dst.name, None)
        failure = None
        try:
            op.PerformOperations()
        except pythoncom.com_error as exc:
            failure = exc
        aborted = op.GetAnyOperationsAborted()
        if failures:
            raise OSError(failures[0])
        if aborted:
            raise OSError("资源管理器复制已取消或未完成，已保留现有文件")
        if failure:
            raise OSError("资源管理器复制失败: " + str(failure))
        if done != total:
            raise OSError("资源管理器仅完成 %d/%d 个文件，请核对后重试" % (done,total))
    finally:
        if cookie is not None:
            op.Unadvise(cookie)
        op = sink = None
        pythoncom.CoUninitialize()
