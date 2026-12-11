param([string]$OutFile, [int]$Seconds = 900)
$end = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt $end) {
  try {
    $m = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -ErrorAction Stop
    $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -ErrorAction Stop | Where-Object { $_.Name -eq '_Total' } | Select-Object -First 1
    [pscustomobject]@{
      ts = (Get-Date).ToString('o')
      pages_input_per_sec = [int64]$m.PagesInputPerSec
      disk_read_bytes_per_sec = if ($d) { [int64]$d.DiskReadBytesPerSec } else { 0 }
      disk_reads_per_sec = if ($d) { [int64]$d.DiskReadsPerSec } else { 0 }
      available_mb = [int64]$m.AvailableMBytes
    } | Export-Csv -Path $OutFile -Append -NoTypeInformation
  } catch { }
  Start-Sleep -Milliseconds 1000
}
