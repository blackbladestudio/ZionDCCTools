<#
.SYNOPSIS
BlackBladeHub 侧安装/更新 ZionDCCTools（Maya）脚本模板（适配 Private GitHub Releases）。

.DESCRIPTION
对齐 BlackBladeHub/resources/tools/install_assethive.ps1 的校验与重试约定：
- 查询 blackbladestudio/ZionDCCTools 的 latest stable release（SemVer vX.Y.Z）。
- 通过 GitHub API asset URL + Authorization Bearer 拉取私有 Release 附件，并在 302 跳转到签名对象存储时剥离 Authorization 头。
- 强制校验配对 .sha256 文件后，再经临时 staging 目录切换安装目录，保留 Documents\maya\ZionTools_UserData。
- 若 Release 同时附带 LegacyHH 包，仅在用户目录尚无 LegacyHH（或指定 -ForceLegacyHH）时下载解压，避免日常更新重复拉取大包。
- 传入 -LocalReleaseDir 时可直接基于本地 dist 目录执行离线安装或 -DownloadOnly 校验测试。
#>
param(
	[string]$Token = $(if ($env:BLACKBLADE_GITHUB_TOKEN) { $env:BLACKBLADE_GITHUB_TOKEN } else { $env:GITHUB_TOKEN }),
	[string]$InstallRoot = $(Join-Path $env:LOCALAPPDATA "BlackBlade\ZionDCCTools\Maya"),
	[string]$LegacyInstallDir,
	[switch]$SkipLegacyHH,
	[switch]$ForceLegacyHH,
	[switch]$DownloadOnly,
	[string]$LocalReleaseDir
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$repo = "blackbladestudio/ZionDCCTools"
$apiUrl = "https://api.github.com/repos/$repo/releases/latest"
$tempDir = Join-Path $env:LOCALAPPDATA "Temp\ZionDCCTools"
$docsDir = [Environment]::GetFolderPath("MyDocuments")
$userDataDir = Join-Path $docsDir "maya\ZionTools_UserData"
# 将 LegacyHH 默认放在 InstallRoot 同级目录，便于通过 -InstallRoot D:\BlackBlade\ZionDCCTools\Maya 整体避开 C 盘占用。
$installParent = Split-Path ([IO.Path]::GetFullPath($InstallRoot)) -Parent
if (-not $LegacyInstallDir) {
	$LegacyInstallDir = Join-Path $installParent "LegacyHH"
}
$legacyInstallDir = [IO.Path]::GetFullPath($LegacyInstallDir)
$legacyStampPath = Join-Path $legacyInstallDir ".zion_legacy_hh_release.json"

function Write-Step([string]$message) {
	Write-Host "[ZION-DCC] $message"
}

function Get-WinLongPath([string]$path) {
	$full = [System.IO.Path]::GetFullPath($path)
	if ($full.StartsWith("\\?\")) { return $full }
	if ($full.StartsWith("\\")) { return "\\?\UNC\" + $full.Substring(2) }
	return "\\?\" + $full
}

function Invoke-ReleaseRequest([scriptblock]$Operation, [string]$Label) {
	for ($attempt = 1; $attempt -le 3; $attempt++) {
		try {
			return (& $Operation)
		} catch {
			$failure = $_.Exception
			$networkFailure = $failure -as [Net.WebException]
			while (-not $networkFailure -and $failure.InnerException) {
				$failure = $failure.InnerException
				$networkFailure = $failure -as [Net.WebException]
			}
			$retryable = $false
			if ($networkFailure) {
				if ($networkFailure.Response) {
					$status = [int]$networkFailure.Response.StatusCode
					$retryable = $status -in @(408, 429, 500, 502, 503, 504)
				} else {
					$retryable = $networkFailure.Status -notin @(
						[Net.WebExceptionStatus]::TrustFailure,
						[Net.WebExceptionStatus]::SecureChannelFailure
					)
				}
			}
			if (-not $retryable -or $attempt -eq 3) { throw }
			Write-Step "retry: $Label ($attempt/3): $($_.Exception.Message)"
			Start-Sleep -Seconds (2 * $attempt)
		}
	}
}

function Assert-TrustedAssetApiUrl([string]$url) {
	$uri = [Uri]$url
	$prefix = "/repos/$repo/releases/assets/"
	if ($uri.Scheme -ne "https" -or $uri.Host -ne "api.github.com" -or -not $uri.AbsolutePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
		throw "Untrusted GitHub asset API URL: $url"
	}
}

function Download-PrivateReleaseAsset([string]$assetApiUrl, [string]$outFile, [string]$bearerToken, [int]$timeoutSec) {
	Assert-TrustedAssetApiUrl $assetApiUrl
	# Private Release 资产下载必须先向 api.github.com 请求签名跳转地址，跳转后再去掉 Authorization 头以免对象存储拒收。
	Invoke-ReleaseRequest {
		$req = [Net.HttpWebRequest]::Create($assetApiUrl)
		$req.Method = "GET"
		$req.UserAgent = "BlackBlade-Hub"
		$req.Accept = "application/octet-stream"
		$req.Headers.Add("X-GitHub-Api-Version", "2022-11-28")
		$req.Headers.Add("Authorization", "Bearer $bearerToken")
		$req.AllowAutoRedirect = $false
		$req.Timeout = $timeoutSec * 1000
		$req.ReadWriteTimeout = $timeoutSec * 1000

		$downloadUri = $null
		$response = $null
		try {
			$response = $req.GetResponse()
			# .NET Framework 在 AllowAutoRedirect = $false 时对 3xx 直接返回响应，不抛 WebException。
			if ([int]$response.StatusCode -in @(301, 302, 303, 307, 308)) {
				$downloadUri = [Uri]$response.Headers["Location"]
			} else {
				$inStream = $response.GetResponseStream()
				$outStream = [IO.File]::Create($outFile)
				try { $inStream.CopyTo($outStream) } finally { $outStream.Dispose(); $inStream.Dispose() }
				return
			}
		} catch [Net.WebException] {
			$webResp = $_.Exception.Response -as [Net.HttpWebResponse]
			if ($webResp -and [int]$webResp.StatusCode -in @(301, 302, 303, 307, 308)) {
				$location = $webResp.Headers["Location"]
				$webResp.Close()
				$downloadUri = [Uri]$location
			} else {
				throw
			}
		} finally {
			if ($response) { $response.Close() }
		}

		if (-not $downloadUri -or $downloadUri.Scheme -ne "https") {
			throw "Invalid redirect URL while downloading asset: $assetApiUrl"
		}
		$cdnReq = [Net.HttpWebRequest]::Create($downloadUri)
		$cdnReq.Method = "GET"
		$cdnReq.UserAgent = "BlackBlade-Hub"
		$cdnReq.Timeout = $timeoutSec * 1000
		$cdnReq.ReadWriteTimeout = $timeoutSec * 1000
		$cdnResp = $cdnReq.GetResponse()
		try {
			$inStream = $cdnResp.GetResponseStream()
			$outStream = [IO.File]::Create($outFile)
			try { $inStream.CopyTo($outStream) } finally { $outStream.Dispose(); $inStream.Dispose() }
		} finally {
			$cdnResp.Close()
		}
	} (Split-Path $outFile -Leaf)
}

function Verify-Sha256([string]$filePath, [string]$checksumPath, [string]$expectedName) {
	$rawChecksum = Get-Content -LiteralPath $checksumPath -Raw -Encoding UTF8
	if ([string]::IsNullOrWhiteSpace($rawChecksum)) {
		throw "Empty checksum file for $expectedName"
	}
	$checksumText = $rawChecksum.Trim()
	$escaped = [Regex]::Escape($expectedName)
	$match = [Regex]::Match($checksumText, "^([a-fA-F0-9]{64})\s+\*?$escaped$")
	if (-not $match.Success) {
		throw "Invalid checksum file format for $expectedName"
	}
	$expectedHash = $match.Groups[1].Value.ToLowerInvariant()
	$actualHash = (Get-FileHash -LiteralPath $filePath -Algorithm SHA256).Hash.ToLowerInvariant()
	if ($actualHash -ne $expectedHash) {
		throw "SHA-256 verification failed for $expectedName (expected $expectedHash, got $actualHash)"
	}
	Write-Step "verified: $expectedName ($actualHash)"
	return $actualHash
}

function Expand-ZipSafe([string]$zipPath, [string]$destDir, [switch]$StripLegacyPrefix) {
	Add-Type -AssemblyName System.IO.Compression.FileSystem
	$destFull = [IO.Path]::GetFullPath($destDir)
	$destLong = Get-WinLongPath $destFull
	if ([IO.Directory]::Exists($destLong)) {
		[IO.Directory]::Delete($destLong, $true)
	}
	[IO.Directory]::CreateDirectory($destLong) | Out-Null

	$archive = [IO.Compression.ZipFile]::OpenRead($zipPath)
	try {
		foreach ($entry in $archive.Entries) {
			$normalized = $entry.FullName.Replace("\", "/").TrimStart("/")
			if (-not $normalized) { continue }
			$parts = $normalized -split "/" | Where-Object { $_ -and $_ -ne "." }
			if ($parts.Count -eq 0) { continue }
			foreach ($part in $parts) {
				if ($part -eq ".." -or $part.Contains(":")) {
					throw "Unsafe path inside ZIP: $($entry.FullName)"
				}
			}
			if ($StripLegacyPrefix -and $parts[0].Equals("LegacyHH", [StringComparison]::OrdinalIgnoreCase)) {
				if ($parts.Count -eq 1) { continue }
				$parts = $parts[1..($parts.Count - 1)]
			}
			$relPath = $parts -join "\"
			$targetLong = Get-WinLongPath (Join-Path $destFull $relPath)
			if ($normalized.EndsWith("/")) {
				[IO.Directory]::CreateDirectory($targetLong) | Out-Null
				continue
			}
			$parentLong = [IO.Path]::GetDirectoryName($targetLong)
			if ($parentLong -and -not [IO.Directory]::Exists($parentLong)) {
				[IO.Directory]::CreateDirectory($parentLong) | Out-Null
			}
			$inStream = $entry.Open()
			$outStream = [IO.File]::Create($targetLong)
			try { $inStream.CopyTo($outStream) } finally { $outStream.Dispose(); $inStream.Dispose() }
		}
	} finally {
		$archive.Dispose()
	}
}

function Swap-Directory([string]$stagingDir, [string]$targetDir) {
	$targetFull = [IO.Path]::GetFullPath($targetDir)
	$parentDir = Split-Path $targetFull -Parent
	New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
	$backupDir = "$targetFull.prev"
	$targetLong = Get-WinLongPath $targetFull
	$stagingLong = Get-WinLongPath $stagingDir
	$backupLong = Get-WinLongPath $backupDir

	if ([IO.Directory]::Exists($backupLong)) {
		[IO.Directory]::Delete($backupLong, $true)
	}
	$movedOld = $false
	try {
		if ([IO.Directory]::Exists($targetLong)) {
			[IO.Directory]::Move($targetLong, $backupLong)
			$movedOld = $true
		}
		[IO.Directory]::Move($stagingLong, $targetLong)
		if ($movedOld -and [IO.Directory]::Exists($backupLong)) {
			[IO.Directory]::Delete($backupLong, $true)
		}
	} catch {
		if ($movedOld -and -not [IO.Directory]::Exists($targetLong) -and [IO.Directory]::Exists($backupLong)) {
			[IO.Directory]::Move($backupLong, $targetLong)
		}
		throw
	}
}

function Acquire-AssetPair($assetObj, $checksumObj, [string]$label, [int]$timeoutSec) {
	if ($LocalReleaseDir -and -not $DownloadOnly) {
		$hash = Verify-Sha256 $assetObj.localPath $checksumObj.localPath $assetObj.name
		return @{
			Name = $assetObj.name
			Path = $assetObj.localPath
			ChecksumPath = $checksumObj.localPath
			Sha256 = $hash
			IsTemp = $false
		}
	}
	New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
	$assetPath = Join-Path $tempDir $assetObj.name
	$checksumPath = Join-Path $tempDir $checksumObj.name
	Remove-Item -LiteralPath $assetPath, $checksumPath -Force -ErrorAction SilentlyContinue
	if ($LocalReleaseDir) {
		Copy-Item -LiteralPath $checksumObj.localPath -Destination $checksumPath -Force
		Copy-Item -LiteralPath $assetObj.localPath -Destination $assetPath -Force
	} else {
		Write-Step "download: $($checksumObj.name)"
		Download-PrivateReleaseAsset $checksumObj.url $checksumPath $Token 60
		Write-Step "download: $label ($($assetObj.name))"
		Download-PrivateReleaseAsset $assetObj.url $assetPath $Token $timeoutSec
	}
	$hash = Verify-Sha256 $assetPath $checksumPath $assetObj.name
	return @{
		Name = $assetObj.name
		Path = $assetPath
		ChecksumPath = $checksumPath
		Sha256 = $hash
		IsTemp = $true
	}
}

try {
	$version = $null
	$assets = @()
	if ($LocalReleaseDir) {
		$resolvedLocal = (Resolve-Path -LiteralPath $LocalReleaseDir).Path
		$manifestPath = Join-Path $resolvedLocal "release.json"
		if (-not (Test-Path -LiteralPath $manifestPath)) {
			throw "LocalReleaseDir 缺少 release.json：$manifestPath"
		}
		$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
		$version = ([string]$manifest.version).Trim()
		$assets = Get-ChildItem -LiteralPath $resolvedLocal -File | ForEach-Object {
			[PSCustomObject]@{ name = $_.Name; localPath = $_.FullName }
		}
		Write-Step "source: local directory $resolvedLocal (v$version)"
	} else {
		if (-not $Token) {
			throw "缺少 GitHub Token：请传入 -Token 或设置环境变量 BLACKBLADE_GITHUB_TOKEN / GITHUB_TOKEN（仅需 Contents: Read-only）。"
		}
		$headers = @{
			"User-Agent" = "BlackBlade-Hub"
			"Accept" = "application/vnd.github+json"
			"X-GitHub-Api-Version" = "2022-11-28"
			"Authorization" = "Bearer $Token"
		}
		Write-Step "release: querying latest stable release from $repo"
		$release = Invoke-ReleaseRequest { Invoke-RestMethod -Uri $apiUrl -Headers $headers -UseBasicParsing -TimeoutSec 30 } "release query"
		if ($release.draft -or $release.prerelease) {
			throw "Latest $repo release is not stable"
		}
		$version = ([string]$release.tag_name).Trim() -replace "^[vV]", ""
		$assets = @($release.assets)
	}

	if ($version -notmatch "^\d+\.\d+\.\d+$") {
		throw "Invalid release version: $version"
	}

	$coreName = "ZionDCCTools-Maya-$version-win64.zip"
	$coreShaName = "$coreName.sha256"
	$coreAsset = @($assets | Where-Object { $_.name -ceq $coreName })
	$coreShaAsset = @($assets | Where-Object { $_.name -ceq $coreShaName })
	if ($coreAsset.Count -ne 1 -or $coreShaAsset.Count -ne 1) {
		throw "Release 必须精确包含 $coreName 与 $coreShaName"
	}
	$coreDownloaded = Acquire-AssetPair $coreAsset[0] $coreShaAsset[0] "Maya core" 300

	$legacyDownloaded = $null
	$legacyCandidates = @($assets | Where-Object { $_.name -cmatch "^ZionDCCTools-Maya-LegacyHH-\d+\.\d+\.\d+-win64\.zip$" })
	if (-not $SkipLegacyHH -and $legacyCandidates.Count -eq 1) {
		$legacyAsset = $legacyCandidates[0]
		$legacyShaName = "$($legacyAsset.name).sha256"
		$legacyShaAsset = @($assets | Where-Object { $_.name -ceq $legacyShaName })
		if ($legacyShaAsset.Count -ne 1) {
			throw "Release 缺少配对校验文件：$legacyShaName"
		}
		$legacyExists = Test-Path -LiteralPath (Join-Path $legacyInstallDir "files\deploy\database.db")
		if ($DownloadOnly -or $ForceLegacyHH -or -not $legacyExists) {
			$legacyDownloaded = Acquire-AssetPair $legacyAsset $legacyShaAsset[0] "LegacyHH pack" 1200
		} else {
			Write-Step "legacy: already installed at $legacyInstallDir, skipping download (pass -ForceLegacyHH to refresh)"
		}
	}

	if ($DownloadOnly) {
		Write-Step "download-only: verified $($coreDownloaded.Path)"
		if ($legacyDownloaded) {
			Write-Step "download-only: verified $($legacyDownloaded.Path)"
		}
		exit 0
	}

	$coreStaging = "$InstallRoot.staging"
	Write-Step "install: extracting Maya core to $InstallRoot"
	Expand-ZipSafe -zipPath $coreDownloaded.Path -destDir $coreStaging
	Swap-Directory -stagingDir $coreStaging -targetDir $InstallRoot

	if ($legacyDownloaded) {
		$legacyStaging = "$legacyInstallDir.staging"
		Write-Step "install: extracting LegacyHH to $legacyInstallDir"
		Expand-ZipSafe -zipPath $legacyDownloaded.Path -destDir $legacyStaging -StripLegacyPrefix
		$stamp = ConvertTo-Json @{ asset = $legacyDownloaded.Name; sha256 = $legacyDownloaded.Sha256 } -Compress
		[IO.File]::WriteAllText((Get-WinLongPath (Join-Path $legacyStaging ".zion_legacy_hh_release.json")), $stamp, (New-Object Text.UTF8Encoding($false)))
		Swap-Directory -stagingDir $legacyStaging -targetDir $legacyInstallDir
	}

	$installBat = Join-Path $InstallRoot "InstallZionTools.bat"
	if (-not (Test-Path -LiteralPath $installBat)) {
		throw "解压结果缺少 InstallZionTools.bat：$installBat"
	}
	Write-Step "register: updating Maya module file"
	$psi = New-Object Diagnostics.ProcessStartInfo
	$psi.FileName = "cmd.exe"
	$psi.Arguments = "/d /c `"`"$installBat`" /nopause `"$legacyInstallDir`"`""
	$psi.WorkingDirectory = $InstallRoot
	$psi.RedirectStandardOutput = $true
	$psi.RedirectStandardError = $true
	$psi.UseShellExecute = $false
	$psi.CreateNoWindow = $true
	$proc = [Diagnostics.Process]::Start($psi)
	$stdout = $proc.StandardOutput.ReadToEnd()
	$stderr = $proc.StandardError.ReadToEnd()
	$proc.WaitForExit()
	if ($stdout) { Write-Host $stdout.TrimEnd() }
	if ($proc.ExitCode -ne 0) {
		throw "InstallZionTools.bat exited with code $($proc.ExitCode): $($stderr.Trim())"
	}

	$modFile = Join-Path $docsDir "maya\modules\ZionTools.mod"
	if (-not (Test-Path -LiteralPath $modFile)) {
		throw "注册脚本返回 0，但未生成 $modFile"
	}
	$expectedRoot = (Join-Path ([IO.Path]::GetFullPath($InstallRoot)) "ZionTools").Replace("\", "/")
	$modText = Get-Content -LiteralPath $modFile -Raw -Encoding UTF8
	if (-not $modText.Contains($expectedRoot)) {
		throw "ZionTools.mod 未指向预期路径：$expectedRoot"
	}

	if ($coreDownloaded -and $coreDownloaded.IsTemp) {
		Remove-Item -LiteralPath $coreDownloaded.Path, $coreDownloaded.ChecksumPath -Force -ErrorAction SilentlyContinue
	}
	if ($legacyDownloaded -and $legacyDownloaded.IsTemp) {
		Remove-Item -LiteralPath $legacyDownloaded.Path, $legacyDownloaded.ChecksumPath -Force -ErrorAction SilentlyContinue
	}
	Write-Step "success: ZionDCCTools Maya $version installed"
	exit 0
} catch {
	[Console]::Error.WriteLine("[ZION-DCC] error: $($_.Exception.Message)")
	exit 1
}
