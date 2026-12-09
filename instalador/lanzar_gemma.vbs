' Abre GEMMA OS sin ventana de consola, usando solo el Python y Node.js incluidos.
Option Explicit
Dim fso, sh, raiz, env, py, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
raiz = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
sh.CurrentDirectory = raiz
Set env = sh.Environment("Process")
env("PATH") = raiz & "\.venv\Scripts;" & raiz & "\runtime\node22;" & raiz & "\runtime\python312;" & env("PATH")
env("PYTHONUTF8") = "1"
py = raiz & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(py) Then
    MsgBox "GEMMA OS no esta instalado correctamente. Ejecuta instalar_windows.bat de nuevo.", 48, "GEMMA OS"
    WScript.Quit 1
End If
cmd = """" & py & """ -X utf8 """ & raiz & "\lanzar.pyw"""
sh.Run cmd, 0, False
