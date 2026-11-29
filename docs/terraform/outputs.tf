output "site_url" {
  description = "配信の URL（HTTPS）"
  value       = "https://${aws_cloudfront_distribution.site.domain_name}/"
}

output "bucket" {
  description = "tools/deploy_s3.sh に渡すバケット名"
  value       = aws_s3_bucket.site.id
}

output "distribution_id" {
  description = "キャッシュの無効化（aws cloudfront create-invalidation）に使う ID"
  value       = aws_cloudfront_distribution.site.id
}
