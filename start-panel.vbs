Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
script = dir & "\floating_panel.py"
shell.CurrentDirectory = dir
shell.Run "pythonw """ & script & """", 0, False
