<#
.SYNOPSIS
  Fill an EMPTY public repository <Owner>/repopilot-demo with the sample issues and PRs in
  demo/issues.json. Run it yourself after creating the repository (see demo/README.md).

.NOTES
  Needs the GitHub CLI (`winget install --id GitHub.cli`) signed in with `gh auth login`.
  It only writes to <Owner>/repopilot-demo and refuses if that repository is not public.
#>
param(
    [Parameter(Mandatory = $true)][string]$Owner
)
$ErrorActionPreference = "Stop"
$repo = "$Owner/repopilot-demo"
$data = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot "issues.json") | ConvertFrom-Json

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "GitHub CLI not found. Install it with: winget install --id GitHub.cli"
}
$visibility = gh repo view $repo --json visibility --jq ".visibility"
if ($visibility -ne "PUBLIC") { throw "$repo must exist and be PUBLIC (got '$visibility')." }

Write-Host "Creating labels..."
foreach ($label in $data.labels) {
    gh label create $label.name --repo $repo --color $label.color --force | Out-Null
}

Write-Host "Creating issues..."
foreach ($issue in $data.issues) {
    $issueArgs = @("issue", "create", "--repo", $repo, "--title", $issue.title, "--body", $issue.body)
    foreach ($l in $issue.labels) { $issueArgs += @("--label", $l) }
    $url = gh @issueArgs
    if ($issue.close) { gh issue close $url --repo $repo | Out-Null }
    Write-Host "  $url"
}

Write-Host "Creating pull requests..."
$work = Join-Path ([IO.Path]::GetTempPath()) ("repopilot-demo-" + [guid]::NewGuid())
gh repo clone $repo $work
Push-Location $work
try {
    if (-not (git log -1 2>$null)) {
        Set-Content -Encoding UTF8 README.md "# repopilot-demo`n`nPublic sample data for the repopilot-mcp demo."
        git add README.md; git commit -m "Initial commit"; git push -u origin HEAD
    }
    $base = git rev-parse --abbrev-ref HEAD
    foreach ($pr in $data.pull_requests) {
        git checkout -b $pr.branch $base
        New-Item -ItemType Directory -Force (Split-Path $pr.file) | Out-Null
        Set-Content -Encoding UTF8 -NoNewline $pr.file $pr.content
        git add $pr.file; git commit -m $pr.title; git push -u origin $pr.branch
        $prArgs = @("pr", "create", "--repo", $repo, "--base", $base, "--head", $pr.branch,
                    "--title", $pr.title, "--body", "Sample pull request for the repopilot-mcp demo.")
        if ($pr.draft) { $prArgs += "--draft" }
        $url = gh @prArgs
        if ($pr.merge) { gh pr merge $url --repo $repo --squash --delete-branch | Out-Null }
        Write-Host "  $url"
        git checkout $base
    }
}
finally {
    Pop-Location
    Remove-Item -Recurse -Force $work
}
Write-Host "Done. Repository: https://github.com/$repo"
