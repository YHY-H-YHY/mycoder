$p = Get-CimInstance Win32_Process -Filter "name='python.exe'" | Where-Object { $_.CommandLine -like '*mcp_echo_server*' }
if ($p) { $p | ForEach-Object { "echo pid=" + $_.ProcessId } } else { "no echo server process" }
