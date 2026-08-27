$body = '{"dry_run": false, "max_iterations": 3}'
$resp = Invoke-WebRequest -Uri "http://127.0.0.1:8088/api/task/start" -Method Post -ContentType "application/json" -Body $body -UseBasicParsing
Write-Output $resp.Content
