# 자동 테스트 (인터넷·인증키 불필요):  .\dev\test.ps1
. "$PSScriptRoot\_python.ps1"
& $py -m unittest discover -s (Join-Path $DEV 'tests') -t (Join-Path $DEV 'tests') -v
exit $LASTEXITCODE
