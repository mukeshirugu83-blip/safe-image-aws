param(
    [Parameter(Mandatory=$true)][string]$StackName,
    [Parameter(Mandatory=$true)][string]$CognitoDomainPrefix,
    [string]$Region = "ap-south-1",
    [string]$Profile = "default",
    [double]$ConfidenceThreshold = 75
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) { throw "AWS CLI v2 is required. Install it and reopen PowerShell." }
aws sts get-caller-identity --profile $Profile --region $Region | Out-Null
if ($LASTEXITCODE -ne 0) { throw "AWS credentials/profile not working. Run aws configure --profile $Profile." }

$AccountId = aws sts get-caller-identity --query Account --output text --profile $Profile --region $Region
$ArtifactBucket = "image-moderation-artifacts-$AccountId-$Region"
aws s3api head-bucket --bucket $ArtifactBucket --profile $Profile 2>$null
if ($LASTEXITCODE -ne 0) {
    if ($Region -eq "us-east-1") { aws s3api create-bucket --bucket $ArtifactBucket --region $Region --profile $Profile | Out-Null }
    else { aws s3api create-bucket --bucket $ArtifactBucket --region $Region --create-bucket-configuration LocationConstraint=$Region --profile $Profile | Out-Null }
}

$Package = Join-Path $Root "lambda-package.zip"
if (Test-Path $Package) { Remove-Item $Package -Force }
Compress-Archive -Path (Join-Path $Root "lambda\handler.py") -DestinationPath $Package -Force
aws s3 cp $Package "s3://$ArtifactBucket/lambda-package.zip" --profile $Profile --region $Region
if ($LASTEXITCODE -ne 0) { throw "Could not upload Lambda package." }

aws cloudformation deploy --template-file (Join-Path $Root "template.yaml") --stack-name $StackName --capabilities CAPABILITY_IAM --parameter-overrides "ArtifactBucket=$ArtifactBucket" "ArtifactKey=lambda-package.zip" "CognitoDomainPrefix=$CognitoDomainPrefix" "ConfidenceThreshold=$ConfidenceThreshold" --profile $Profile --region $Region
if ($LASTEXITCODE -ne 0) { throw "CloudFormation deployment failed. Review the stack events in AWS Console." }

$Bucket = aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='ModerationBucketName'].OutputValue | [0]" --output text --profile $Profile --region $Region
$Function = aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='LambdaFunctionName'].OutputValue | [0]" --output text --profile $Profile --region $Region
$Pool = aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue | [0]" --output text --profile $Profile --region $Region
$Client = aws cloudformation describe-stacks --stack-name $StackName --query "Stacks[0].Outputs[?OutputKey=='UserPoolClientId'].OutputValue | [0]" --output text --profile $Profile --region $Region

# Configure S3 -> Lambda after stack creation to avoid CloudFormation circular dependencies.
$Notification = @{ LambdaFunctionConfigurations = @(@{ LambdaFunctionArn = (aws lambda get-function --function-name $Function --query Configuration.FunctionArn --output text --profile $Profile --region $Region); Events = @("s3:ObjectCreated:*"); Filter = @{ Key = @{ FilterRules = @(@{ Name="prefix"; Value="uploads/" }) } } }) } | ConvertTo-Json -Depth 8
$NotificationFile = Join-Path $env:TEMP "moderation-s3-notification.json"
[IO.File]::WriteAllText($NotificationFile, $Notification)
aws s3api put-bucket-notification-configuration --bucket $Bucket --notification-configuration "file://$NotificationFile" --profile $Profile --region $Region
if ($LASTEXITCODE -ne 0) { throw "Could not configure S3 notification. Check Lambda permission and bucket notification settings." }

$ClientSecret = aws cognito-idp describe-user-pool-client --user-pool-id $Pool --client-id $Client --query UserPoolClient.ClientSecret --output text --profile $Profile --region $Region
$CookieSecret = [Convert]::ToBase64String((1..48 | ForEach-Object { Get-Random -Maximum 256 } | ForEach-Object { [byte]$_ }))
$SecretsDir = Join-Path $Root ".streamlit"
New-Item -ItemType Directory -Force -Path $SecretsDir | Out-Null
$Secrets = @"
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "$CookieSecret"

[auth.cognito]
client_id = "$Client"
client_secret = "$ClientSecret"
server_metadata_url = "https://cognito-idp.$Region.amazonaws.com/$Pool/.well-known/openid-configuration"

[aws]
region = "$Region"
bucket = "$Bucket"
database = "image_moderation"
workgroup = "image-moderation"
"@
[IO.File]::WriteAllText((Join-Path $SecretsDir "secrets.toml"), $Secrets)

Write-Host "Deployment complete." -ForegroundColor Green
Write-Host "Bucket: $Bucket"
Write-Host "User Pool: $Pool"
Write-Host "Next: run .\scripts\run-local.ps1"
