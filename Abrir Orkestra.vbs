' Orkestra - abre o painel. Sobe o servidor local sem janela (se ainda nao estiver no ar) e abre a tela como app.
' Usa a pasta onde este arquivo esta; a porta vem do orkestra.env (PORTA=), padrao 8765.
Option Explicit
Dim sh, fs, raiz, app, porta, url, i, nav
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
raiz = fs.GetParentFolderName(WScript.ScriptFullName)
app = raiz & "\app"
porta = LerPorta()
url = "http://127.0.0.1:" & porta & "/"

If Not NoAr() Then
  sh.CurrentDirectory = app
  On Error Resume Next
  sh.Run "pyw """ & app & "\servidor.py""", 0, False
  If Err.Number <> 0 Then
    Err.Clear
    sh.Run "pythonw """ & app & "\servidor.py""", 0, False
  End If
  On Error GoTo 0
  For i = 1 To 60
    WScript.Sleep 250
    If NoAr() Then Exit For
  Next
End If

nav = ""
For Each i In Array(sh.ExpandEnvironmentStrings("%ProgramFiles%\Google\Chrome\Application\chrome.exe"), _
                    sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"), _
                    sh.ExpandEnvironmentStrings("%LocalAppData%\Google\Chrome\Application\chrome.exe"), _
                    sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"))
  If nav = "" And fs.FileExists(i) Then nav = i
Next
If nav <> "" Then
  sh.Run """" & nav & """ --app=" & url & " --start-maximized", 1, False
Else
  sh.Run url, 1, False
End If

Function LerPorta()
  Dim f, l, p
  LerPorta = "8765"
  If Not fs.FileExists(raiz & "\orkestra.env") Then Exit Function
  Set f = fs.OpenTextFile(raiz & "\orkestra.env", 1)
  Do Until f.AtEndOfStream
    l = Trim(f.ReadLine)
    p = InStr(UCase(l), "PORTA=")   ' aceita a marca BOM do UTF-8 no inicio do arquivo
    If p > 0 And p <= 4 And InStr(l, "#") = 0 Then LerPorta = Trim(Mid(l, p + 6))
  Loop
  f.Close
End Function

Function NoAr()
  Dim x
  On Error Resume Next
  Set x = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  x.setTimeouts 500, 500, 500, 500
  x.open "GET", url, False
  x.send
  NoAr = (Err.Number = 0)
  If NoAr Then NoAr = (x.Status = 200)
End Function
