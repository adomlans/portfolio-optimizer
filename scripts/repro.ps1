<#
.SYNOPSIS
  仓库统一入口（Windows / PowerShell 7+）。

.DESCRIPTION
  本机 Bash 不可用，故不引入 Makefile；这里是所有常用动作的唯一入口。
  中文输出一律带 -X utf8（本仓 manifest / 报告含非 GBK 字符）。
  任一步失败立即抛出并以非 0 退出，绝不"报个警告继续跑"。

.PARAMETER Task
  test | check-app | check-docs | check-all | check-data | reproduce | v2-tables | help

.PARAMETER Python
  解释器路径，默认取 PATH 里的 python。

.EXAMPLE
  pwsh -File scripts\repro.ps1 test
  pwsh -File scripts\repro.ps1 check-all
  pwsh -File scripts\repro.ps1 test -Python "C:\Users\me\anaconda3\python.exe"
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('test', 'check-app', 'check-docs', 'check-all', 'check-data', 'reproduce', 'v2-tables', 'help')]
    [string]$Task = 'help',

    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Invoke-Py {
    param([string[]]$PyArgs)
    & $Python -X utf8 @PyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "命令失败（exit=$LASTEXITCODE）：$Python -X utf8 $($PyArgs -join ' ')"
    }
}

switch ($Task) {
    'test' {
        Invoke-Py @('-m', 'pytest', '-q')
    }
    'check-app' {
        Invoke-Py @('scripts\check_app.py')
    }
    'check-docs' {
        # 白名单式校验：五组超额 / 前 20 期 −7.66pp / 夏普差 + p 值，只锁对外结论
        Invoke-Py @('scripts\check_docs_numbers.py')
    }
    'check-all' {
        Invoke-Py @('-m', 'pytest', '-q')
        Invoke-Py @('scripts\check_app.py')
        Invoke-Py @('scripts\check_docs_numbers.py')
    }
    'check-data' {
        # 需要 data/prices/ 缓存；缺失时脚本会明确报缺哪个文件，不会静默跳过
        Invoke-Py @('scripts\verify_prices.py')
    }
    'reproduce' {
        Invoke-Py @('main.py', '--source', 'real')
    }
    'v2-tables' {
        # 需要 .tmp/v11/ 五组回测结果；冻结小表已入仓，本动作只在需要重建时用
        Invoke-Py @(
            'scripts\build_v2_demo_data.py',
            '--runs-root', '.tmp\v11',
            '--attrib', 'outputs\v2\attrib_2022.csv',
            '--lowvol', 'outputs\v2\lowvol_2022.csv',
            '--attrib-first20', 'outputs\v2\attrib_first20.csv',
            '--out', 'outputs\v2'
        )
    }
    default {
        Get-Help $PSCommandPath -Detailed
        Write-Host ''
        Write-Host '可用任务：test | check-app | check-all | check-data | reproduce | v2-tables'
    }
}
