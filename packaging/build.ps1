# Builds the portable in this folder: Python, nine packages, llama.cpp and the model.
# Every download has a fixed address and SHA-256. Nothing is installed outside this folder.
[CmdletBinding()]
param([switch]$SkipModel)

$ErrorActionPreference = "Stop"
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$runtime = Join-Path $root "runtime"
$work = Join-Path $runtime "download"
$ready = Join-Path $runtime "READY.txt"
$curl = Join-Path ([Environment]::SystemDirectory) "curl.exe"
$tar = Join-Path ([Environment]::SystemDirectory) "tar.exe"

$python = @("python.tar.gz", "8152ff5b6c6c044ddbbaa3531dda59cb9ce5bd6cb670d4c9ac2e3ab91afa8778",
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16%2B20261124-x86_64-pc-windows-msvc-install_only.tar.gz")
$llama = "https://github.com/ggml-org/llama.cpp/releases/download/b9976/"
$server = @(
    @("server.zip", "6dbe0c9854632af2e7b4bf7f3a39a8f1a7f13a8cadbce917cfba99e34347b1ee", ($llama + "llama-b9976-bin-win-cuda-13.3-x64.zip")),
    @("cuda.zip", "1462a050eb4c684921ba51dcc4cc488a036674c3e73e9945ee705b854808d03e", ($llama + "cudart-llama-bin-win-cuda-13.3-x64.zip")))
$modelName = "Qwen3VL-4B-Instruct-Q4_K_M.gguf"
$model = @($modelName, "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a",
    "https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/1cd86afb9a95c410a6038ab3b40d8b578c892266/$modelName")
$serverFiles = @("llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll", "mtmd.dll",
    "ggml.dll", "ggml-base.dll", "ggml-rpc.dll", "libomp140.x86_64.dll", "ggml-cuda.dll",
    "cudart64_13.dll", "cublas64_13.dll", "cublasLt64_13.dll")

function Assert-OrdinaryFolder([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "$Path is a link. Use an ordinary folder." }
}

function Invoke-Checked([string]$Program, [string[]]$Arguments, [string]$Step) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with exit code $LASTEXITCODE." }
}

function Get-Verified($Item, [string]$Folder) {
    $target = Join-Path $Folder $Item[0]
    if (-not [IO.File]::Exists($target)) {
        Write-Host "Downloading $($Item[0])..."
        $part = "$target.part"
        Invoke-Checked $curl @("--disable", "--fail", "--location", "--proto", "=https", "--retry", "2", "--progress-bar",
            "--output", $part, $Item[2]) "Download of $($Item[0])"
        [IO.File]::Move($part, $target)
    }
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $Item[1]) {
        [IO.File]::Delete($target)
        throw "$($Item[0]) does not match its checksum and was removed."
    }
    return $target
}

foreach ($folder in @($runtime, $work, (Join-Path $root "models"))) {
    Assert-OrdinaryFolder $folder
    [IO.Directory]::CreateDirectory($folder) | Out-Null
}
if ([IO.File]::Exists($ready)) { [IO.File]::Delete($ready) }

$pythonRoot = Join-Path $runtime "python"
if (-not [IO.File]::Exists((Join-Path $pythonRoot "python312._pth"))) {
    if ([IO.Directory]::Exists($pythonRoot)) { throw "runtime\python is incomplete. Delete that folder and start again." }
    $archive = Get-Verified $python $work
    Invoke-Checked $tar @("-xf", $archive, "-C", $runtime) "Unpacking Python"
    $exe = Join-Path $pythonRoot "python.exe"
    Invoke-Checked $exe @("-I", "-B", "-m", "pip", "--isolated", "install", "--disable-pip-version-check", "--no-input",
        "--no-cache-dir", "--no-deps", "--require-hashes", "--only-binary=:all:", "--index-url", "https://pypi.org/simple",
        "-r", (Join-Path $PSScriptRoot "runtime.lock")) "Installing packages"
    # Python then looks for code only in these folders, wherever the portable is moved.
    [IO.File]::WriteAllLines((Join-Path $pythonRoot "python312._pth"),
        @("Lib", "DLLs", "Lib\site-packages", "..\..", "import site"), [Text.Encoding]::ASCII)
}

$serverRoot = Join-Path $runtime "llama-server"
if (-not [IO.File]::Exists((Join-Path $serverRoot "llama-server.exe"))) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Directory]::CreateDirectory($serverRoot) | Out-Null
    foreach ($item in $server) {
        $zip = [IO.Compression.ZipFile]::OpenRead((Get-Verified $item $work))
        try {
            foreach ($entry in $zip.Entries) {
                if ($serverFiles -contains $entry.Name -or $entry.Name -clike "ggml-cpu-*.dll") {
                    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $serverRoot $entry.Name), $true)
                }
            }
        } finally { $zip.Dispose() }
    }
    foreach ($name in $serverFiles) {
        if (-not [IO.File]::Exists((Join-Path $serverRoot $name))) { throw "$name is missing from the llama.cpp download." }
    }
}

if (-not $SkipModel) { Get-Verified $model (Join-Path $root "models") | Out-Null }
Invoke-Checked (Join-Path $pythonRoot "python.exe") @("-I", "-B", "-X", "utf8", "-c",
    "import app.kira.window, app.inference.llama_server_backend") "Start check"
[IO.Directory]::Delete($work, $true)
if (-not $SkipModel) { [IO.File]::WriteAllText($ready, "Built $(Get-Date -Format s)`r`n") }
Write-Host "Done."
