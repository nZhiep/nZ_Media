' Mo Doc Viet (100% Local) KHONG hien cua so console: uu tien .venv\Scripts\pythonw.exe.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
Function Chay(exe)
  On Error Resume Next
  Err.Clear
  sh.Run exe & " """ & dir & "\app.py""", 1, False
  Chay = (Err.Number = 0)
  On Error GoTo 0
End Function
venvPyw = dir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPyw) Then
  Chay """" & venvPyw & """"
ElseIf Not Chay("pyw") Then
  If Not Chay("pythonw") Then
    If Not Chay("py") Then
      MsgBox "Chua co moi truong Python/.venv. Chay install.bat truoc.", 48, "Doc Viet"
    End If
  End If
End If
