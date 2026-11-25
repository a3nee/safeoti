<#
  SafeOti - assina executaveis com um certificado AUTOASSINADO (so para testes).

  Usa Set-AuthenticodeSignature (incluido no Windows), por isso nao precisa do signtool.
  Na primeira execucao cria o certificado em Cert:\CurrentUser\My; depois reutiliza-o.
  Uma assinatura autoassinada NAO evita o aviso do SmartScreen noutros PCs: para isso
  e preciso um certificado de uma autoridade reconhecida (ou o Azure Trusted Signing).

  Uso:
    powershell -NoProfile -ExecutionPolicy Bypass -File installer\sign.ps1 dist\SafeOti.exe [outros.exe]
    ... -Confiar   instala tambem o certificado como confiavel neste PC (CurrentUser),
                   para o Windows mostrar a assinatura como valida. O Windows pede confirmacao.
#>
param(
    [Parameter(Mandatory = $true, ValueFromRemainingArguments = $true)]
    [string[]] $Ficheiros,
    [switch] $Confiar
)

$ErrorActionPreference = 'Stop'
$Sujeito = 'CN=SafeOti (teste) - Antonio Nunes'
$Timestamp = 'http://timestamp.digicert.com'

$cert = Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert |
    Where-Object { $_.Subject -eq $Sujeito -and $_.NotAfter -gt (Get-Date).AddDays(1) } |
    Sort-Object NotAfter -Descending | Select-Object -First 1

if (-not $cert) {
    Write-Host "A criar o certificado autoassinado '$Sujeito' ..."
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $Sujeito `
        -CertStoreLocation Cert:\CurrentUser\My -KeyAlgorithm RSA -KeyLength 3072 `
        -HashAlgorithm SHA256 -NotAfter (Get-Date).AddYears(3)
}
Write-Host "Certificado: $($cert.Subject) [$($cert.Thumbprint)], valido ate $($cert.NotAfter.ToString('yyyy-MM-dd'))"

if ($Confiar) {
    $raiz = Get-ChildItem Cert:\CurrentUser\Root | Where-Object Thumbprint -eq $cert.Thumbprint
    if (-not $raiz) {
        $tmp = Join-Path $env:TEMP 'SafeOti-teste.cer'
        Export-Certificate -Cert $cert -FilePath $tmp | Out-Null
        Import-Certificate -FilePath $tmp -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
        Import-Certificate -FilePath $tmp -CertStoreLocation Cert:\CurrentUser\TrustedPublisher | Out-Null
        Remove-Item $tmp -Force
        Write-Host 'Certificado instalado como confiavel para este utilizador.'
    }
}

$falhas = 0
foreach ($f in $Ficheiros) {
    if (-not (Test-Path -LiteralPath $f)) {
        Write-Host "[ERRO] Ficheiro nao encontrado: $f"
        $falhas++
        continue
    }
    $caminho = (Resolve-Path -LiteralPath $f).Path
    $r = $null
    try {
        $r = Set-AuthenticodeSignature -FilePath $caminho -Certificate $cert `
            -HashAlgorithm SHA256 -TimestampServer $Timestamp
    } catch {
        Write-Host "Aviso: $($_.Exception.Message)"
    }
    if (-not ($r -and $r.SignerCertificate)) {
        Write-Host 'Sem carimbo temporal (servidor indisponivel?); a assinar sem ele ...'
        $r = Set-AuthenticodeSignature -FilePath $caminho -Certificate $cert -HashAlgorithm SHA256
    }
    # Sem -Confiar o estado e 'UnknownError' (raiz nao confiavel), mas a assinatura fica embutida.
    if ($r.SignerCertificate -and $r.SignerCertificate.Thumbprint -eq $cert.Thumbprint) {
        Write-Host "Assinado: $caminho ($($r.Status))"
    } else {
        Write-Host "[ERRO] Nao foi possivel assinar $caminho : $($r.StatusMessage)"
        $falhas++
    }
}
exit $falhas
