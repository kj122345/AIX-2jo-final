# 전체 실행: 이미지(약 30분) -> 텍스트(약 3시간) -> 요약 · 오류 분석. 이미 끝난 (조건, seed)는 건너뛴다.
# 둘을 동시에 돌리면 CPU 를 나눠 써서 둘 다 느려지므로 차례로 돌린다.
$ErrorActionPreference = "Continue"
$env:PYTHONUTF8 = "1"
$root = $PSScriptRoot
$log = Join-Path $root "results\run_all.log"
New-Item -ItemType Directory -Force (Join-Path $root "results") | Out-Null

function Invoke-Step($dir, $argList) {
    $t = Get-Date
    "=== $(Get-Date -Format 'MM-dd HH:mm:ss') 시작: $dir python $($argList -join ' ')" | Tee-Object -FilePath $log -Append
    Push-Location (Join-Path $root $dir)
    & python -u @argList 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log -Append
    $code = $LASTEXITCODE
    Pop-Location
    "=== 끝: 종료 코드 $code, $([int]((Get-Date) - $t).TotalMinutes)분" | Tee-Object -FilePath $log -Append
}

Invoke-Step "img"  @("img_exp.py", "baseline")
Invoke-Step "img"  @("img_exp.py", "ablation")
Invoke-Step "img"  @("img_exp.py", "summary")
Invoke-Step "img"  @("img_exp.py", "errors", "--cond", "M2 (글 TF-IDF)")
Invoke-Step "text" @("text_exp.py", "baseline", "--jobs", "4")
Invoke-Step "text" @("text_exp.py", "ablation", "--jobs", "4")
Invoke-Step "text" @("text_exp.py", "gov")
Invoke-Step "text" @("summarize.py")
Invoke-Step "text" @("errors.py", "--cond", "v9n")
"=== 전체 끝 $(Get-Date -Format 'MM-dd HH:mm:ss')" | Tee-Object -FilePath $log -Append
