"""任务浮窗的共享绘制，主面板和图标悬停使用同一布局。"""
import time


COLORS={"deliver":"#77b8ff","delivery":"#77b8ff","qa":"#f4c579","sync":"#64d4ba","upload":"#bda3f6","edit":"#7fa8c9","watch":"#7fa8c9"}
BG="#151c27"
INK="#edf3fc"
MUTED="#92a1b7"


def rounded(cv,x,y,right,bottom,r,**kwargs):
    return cv.create_polygon(x+r,y,right-r,y,right,y,right,y+r,right,bottom-r,right,bottom,
        right-r,bottom,x+r,bottom,x,bottom,x,bottom-r,x,y+r,x,y,smooth=True,**kwargs)


def header(cv,width,height,tasks,*,full=True):
    rounded(cv,0,0,width,height,18,fill=BG,outline="#354155")
    live=sum(bool(t.get("live")) for t in tasks)
    cv.create_rectangle(16,19,19,39,fill="#77b8ff",outline="")
    cv.create_text(29,27,text="实时任务 · %d"%live if live else ("剪辑进度 · %d"%len(tasks) if tasks else "视频工作台"),
                   fill=INK,anchor="w",font=("Microsoft YaHei UI",12,"bold"))
    subtitle=("%d 项剪辑监控"% (len(tasks)-live)) if len(tasks)>live else "正在处理，请稍候"
    if not tasks:
        subtitle = "暂无进行中的任务"
    cv.create_text(29,49,text=subtitle,fill=MUTED,anchor="w",font=("Microsoft YaHei UI",8))
    if full:
        start=width-14-24*3-8
        for index,symbol in enumerate(("↻","⇧","⤓")):
            x=start+index*24
            rounded(cv,x,20,x+22,43,6,fill="#202b3b",outline="")
            cv.create_text(x+11,31,text=symbol,fill="#b6c7dd",font=("Segoe UI Symbol",12))
    else:
        cv.create_text(width-24,31,text="↻",fill="#b6c7dd",font=("Segoe UI Symbol",13))
    cv.create_line(16,65,width-16,65,fill="#2a3547")


def hover_summary(task):
    """核对中或目录不可用时，不把暂时没有明细解释成收齐。"""
    if task.get("live"):
        return task.get("kind") or "任务进度", task.get("detail") or "正在处理"
    if task.get("pct") is None:
        return "剪辑进度", task.get("detail") or "正在核对成片"
    current,total = int(task.get("current") or 0),int(task.get("total") or 0)
    ready = total > 0 and current >= total and not task.get("pending_count")
    return ("已输出 %d / %d 集" % (current,total),
            "无缺集" if ready else task.get("detail") or "正在核对缺集")


def task_row(cv,width,y,task):
    color=COLORS.get(task.get("type"),"#77b8ff")
    live=bool(task.get("live"))
    pct=max(0,min(99 if live else 100,int(task.get("pct") or 0)))
    left,right=16,width-16
    rounded(cv,left,y,right,y+82,11,fill="#1d2736",outline="")
    cv.create_text(left+12,y+14,text=str(task.get("kind") or "任务"),
                   fill=color,anchor="w",font=("Microsoft YaHei UI",8,"bold"))
    total,current=int(task.get("total") or 0),int(task.get("current") or 0)
    unit=task.get("unit") or ("视频" if task.get("type")=="qa" else "文件")
    count="%d/%d %s"%(current,total,unit) if live and total else "%d/%d 集"%(current,total) if total else "准备中"
    if task.get("pct") is None:
        count = "共 %d 集" % total if total else ""
    cv.create_text(left+58,y+14,text=count,fill=MUTED,anchor="w",font=("Microsoft YaHei UI",8))
    project=str(task.get("project") or "未命名项目")
    max_chars=max(8,int((width-122)/14))
    title=project if len(project)<=max_chars else project[:max_chars]+"…"
    cv.create_text(left+12,y+36,text=title,fill=INK,anchor="w",font=("Microsoft YaHei UI",11,"bold"))
    detail=str(task.get("detail") or ("正在准备" if live else "输出进度"))
    max_detail=max(10,int((width-114)/11))
    cv.create_text(left+12,y+56,text=detail[:max_detail]+("…" if len(detail)>max_detail else ""),
                   fill=MUTED,anchor="w",font=("Microsoft YaHei UI",8))
    cx,cy=width-52,y+41
    cv.create_oval(cx-24,cy-24,cx+24,cy+24,outline="#344256",width=3)
    ring=cv.create_arc(cx-24,cy-24,cx+24,cy+24,start=90,extent=-max(.1,pct*3.6),
                       style="arc",outline=color,width=3)
    cv.create_text(cx,cy,text="…" if task.get("pct") is None else "%d%%"%pct,fill=color,font=("Segoe UI",11,"bold"))
    x0,x1=left+12,width-99
    cv.create_line(x0,y+72,x1,y+72,fill="#354155",width=3,capstyle="round")
    bar=cv.create_line(x0,y+72,x0+max(1,(x1-x0)*pct/100),y+72,fill=color,width=3,capstyle="round")
    return bar,ring,x0,x1,y+72,pct


class FlyoutMotion:
    """Tk 主循环内可反向的悬停过渡。进度更新只调整目标位置，不重播动画。"""

    def __init__(self, tip):
        self.tip = tip
        self.job = None
        self.opening = False
        self.level = 0.0
        self.bounds = None

    def show(self, width, height, x, y, direction):
        self.bounds = width, height, x, y, direction
        if self.opening:
            self._paint()
            return
        self._move(True)

    def hide(self):
        if self.opening:
            self._move(False)

    def cancel(self):
        if self.job is not None:
            self.tip.after_cancel(self.job)
            self.job = None

    def _paint(self):
        width, height, x, y, direction = self.bounds
        # 从图标一侧滑入，末段轻微回弹。透明度始终在合法范围内。
        level = self.level
        offset = (1 - level) * (1 - 2.05 * level)
        px = max(0, x - direction * round(12 * offset))
        py = max(0, y + round(7 * offset))
        self.tip.geometry(f"{width}x{height}+{px}+{py}")
        self.tip.attributes("-alpha", level)

    def _move(self, opening):
        self.cancel()
        self.opening = opening
        start, end = self.level, float(opening)
        begin = time.monotonic()
        duration = (0.19 if opening else 0.12) * max(0.35, abs(end - start))

        def frame():
            self.job = None
            t = min(1.0, (time.monotonic() - begin) / duration)
            eased = 1 - (1 - t) ** 2 if opening else t * t
            self.level = start + (end - start) * eased
            self._paint()
            if t < 1:
                self.job = self.tip.after(15, frame)
            elif not opening:
                self.tip.withdraw()

        frame()
        if opening:
            self.tip.deiconify()
            self.tip.lift()
