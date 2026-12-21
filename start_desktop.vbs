' 🎬 视频工作台 — 桌面版无黑窗启动器
' 双击本文件即可，不会弹出 CMD 黑窗口
Dim ws, appDir, cmd
Set ws = CreateObject("WScript.Shell")
appDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
ws.CurrentDirectory = appDir
cmd = "pythonw """ & appDir & "\main_desktop.py"""
If WScript.Arguments.Count = 1 Then
    If WScript.Arguments(0) = "--autostart" Then cmd = cmd & " --autostart"
End If
ws.Run cmd, 1, False
