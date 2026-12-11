$files = Get-ChildItem -Recurse -File -Include *.py,*.js,*.html,*.json,*.bat,*.md,*.txt,*.css
foreach ($f in $files) {
    $c = Get-Content $f -Raw
    $c = $c -replace 'PPTBuddy', 'SlideDiction' -replace 'pptbuddy', 'slidediction' -replace 'PPTBUDDY', 'SLIDEDICTION'
    Set-Content $f $c -Encoding UTF8
}
echo "Done"