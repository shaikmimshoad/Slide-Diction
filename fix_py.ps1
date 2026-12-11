$files = Get-ChildItem -Recurse -File -Include *.py
foreach ($f in $files) {
    $c = Get-Content $f -Raw
    # Fix imports and module references
    $c = $c -replace 'import Slide Diction_translate', 'import slidediction_translate'
    $c = $c -replace 'Slide Diction_TRANSLATE_AVAILABLE', 'SLIDEDICTION_TRANSLATE_AVAILABLE'
    $c = $c -replace '_snapshot_Slide Diction_downloads', '_snapshot_slidediction_downloads'
    $c = $c -replace 'is_Slide Diction_download', 'is_slidediction_download'
    $c = $c -replace 'download_baseline = self._snapshot_Slide Diction_downloads', 'download_baseline = self._snapshot_slidediction_downloads'
    # Fix file prefixes (user-facing filenames keep "Slide Diction")
    $c = $c -replace 'Slide Diction_Bangla_Combined', 'Slide Diction_Bangla_Combined'
    $c = $c -replace 'Slide Diction_Remaining_English', 'Slide Diction_Remaining_English'
    $c = $c -replace 'Slide Diction_UPLOAD', 'Slide Diction_UPLOAD'
    $c = $c -replace 'Slide Diction_backup', 'Slide Diction_backup'
    $c = $c -replace 'Slide Diction_diagnostics', 'Slide Diction_diagnostics'
    $c = $c -replace 'Slide Diction_smart_', 'Slide Diction_smart_'
    # Fix log file
    $c = $c -replace '"Slide Diction.log"', '"Slide Diction.log"'
    $c = $c -replace 'Slide Diction.log', 'Slide Diction.log'
    # Fix the prefixes tuple in is_slidediction_download
    $c = $c -replace 'Slide Diction:', 'Slide Diction:'
    $c = $c -replace 'Slide Dictionï¼š', 'Slide Dictionï¼š'
    $c = $c -replace 'Slide Diction -', 'Slide Diction -'
    $c = $c -replace 'Slide Diction_', 'Slide Diction_'
    $c = $c -replace 'Slide Diction ', 'Slide Diction '
    # Fix CLASSROOM_INBOX paths
    $c = $c -replace 'Slide Diction Classroom Extension', 'Slide Diction Classroom Extension'
    # Fix window titles and app name constants (keep as "Slide Diction" for display)
    $c = $c -replace 'APP_NAME = "Slide Diction"', 'APP_NAME = "Slide Diction"'
    # Fix CSS/JS references in strings
    $c = $c -replace 'SlideDiction', 'Slide Diction'
    Set-Content $f $c -Encoding UTF8
}
echo "Done"