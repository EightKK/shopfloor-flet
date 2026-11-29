# 現品・工程実績管理：S3（非公開）＋ CloudFront（OAC）の最小構成。
# 未検証：この作業環境には terraform も AWS の認証情報も無く、plan／apply／validate はしていない。適用前に必ず plan で確かめること。
#
# - バケットは非公開（パブリックアクセスはすべてブロック）。CloudFront だけが OAC（SigV4 署名）で読む。
# - キャッシュは Cache-Control に従う（ファイルは tools/deploy_s3.sh が no-cache で置く → CloudFront は毎回オリジンに再検証）。
# - 圧縮：CloudFront の自動圧縮（gzip・brotli）を有効にする。app.tar.gz は Content-Type が application/gzip で、
#   CloudFront の自動圧縮の対象の型ではないため二重に圧縮されない（自動圧縮の対象の型・サイズの上限は AWS の資料で要確認）。
# - 独自ドメイン（ACM の証明書・aliases）は入れていない。CloudFront の既定のドメイン（*.cloudfront.net）で HTTPS になる。

terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = var.region
}

# WAF（CLOUDFRONT スコープ）は us-east-1 に作る必要がある
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
}

locals {
  origin_id   = "genpin-s3"
  origin_path = var.site_prefix == "" ? "" : "/${trim(var.site_prefix, "/")}"
}

# ---- S3 ----
resource "aws_s3_bucket" "site" {
  bucket = var.bucket_name
  tags   = var.tags
}

resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# ---- CloudFront（OAC） ----
resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${var.bucket_name}-oac"
  description                       = "genpin static site"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# Cache-Control に従う（最小 0 秒）。gzip・brotli をキャッシュキーに入れて自動圧縮を効かせる
resource "aws_cloudfront_cache_policy" "site" {
  name        = "${var.bucket_name}-honor-origin"
  min_ttl     = 0
  default_ttl = 0
  max_ttl     = 86400
  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_gzip   = true
    enable_accept_encoding_brotli = true
    cookies_config {
      cookie_behavior = "none"
    }
    headers_config {
      header_behavior = "none"
    }
    query_strings_config {
      query_string_behavior = "none"
    }
  }
}

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  comment             = "genpin static site"
  default_root_object = "index.html"
  price_class         = var.price_class
  http_version        = "http2and3"
  web_acl_id          = length(var.allowed_cidrs) > 0 ? aws_wafv2_web_acl.allow_cidrs[0].arn : null
  tags                = var.tags

  origin {
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_id                = local.origin_id
    origin_path              = local.origin_path
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  default_cache_behavior {
    target_origin_id       = local.origin_id
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    cache_policy_id        = aws_cloudfront_cache_policy.site.id
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# CloudFront（このディストリビューション）だけに読ませるバケットポリシー
data "aws_iam_policy_document" "site" {
  statement {
    sid       = "AllowCloudFrontRead"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.site.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket     = aws_s3_bucket.site.id
  policy     = data.aws_iam_policy_document.site.json
  depends_on = [aws_s3_bucket_public_access_block.site]
}

# ---- 任意：接続元 IP の制限（WAF。allowed_cidrs を指定したときだけ作る） ----
resource "aws_wafv2_ip_set" "allow" {
  count              = length(var.allowed_cidrs) > 0 ? 1 : 0
  provider           = aws.us_east_1
  name               = "${var.bucket_name}-allow"
  scope              = "CLOUDFRONT"
  ip_address_version = "IPV4"
  addresses          = var.allowed_cidrs
}

resource "aws_wafv2_web_acl" "allow_cidrs" {
  count    = length(var.allowed_cidrs) > 0 ? 1 : 0
  provider = aws.us_east_1
  name     = "${var.bucket_name}-allow-cidrs"
  scope    = "CLOUDFRONT"

  default_action {
    block {}
  }

  rule {
    name     = "allow-office"
    priority = 1
    action {
      allow {}
    }
    statement {
      ip_set_reference_statement {
        arn = aws_wafv2_ip_set.allow[0].arn
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "allow-office"
      sampled_requests_enabled   = true
    }
  }

  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = "genpin-web-acl"
    sampled_requests_enabled   = true
  }
}
