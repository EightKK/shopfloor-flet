# 現品・工程実績管理（静的サイト）を S3＋CloudFront（OAC）で HTTPS 配信する最小構成の変数。
# 未検証：この作業環境には terraform も AWS の認証情報も無く、plan／apply／validate はしていない。

variable "region" {
  description = "S3 バケットを作るリージョン（CloudFront はグローバル）"
  type        = string
  default     = "ap-northeast-1"
}

variable "bucket_name" {
  description = "静的ファイルを置く S3 バケット名（全世界で一意）"
  type        = string
}

variable "site_prefix" {
  description = "バケット内のプレフィクス。空文字ならバケットの直下。例 \"genpin\" ならバケットの genpin/ の下を CloudFront の URL のルート（/）として配る（origin_path）。このときビルドは --base-url / のまま、配置は tools/deploy_s3.sh <bucket> genpin"
  type        = string
  default     = ""
}

variable "price_class" {
  description = "CloudFront の価格クラス（PriceClass_200 はアジアを含む）"
  type        = string
  default     = "PriceClass_200"
}

variable "allowed_cidrs" {
  description = "社内からだけ見せたいときの接続元 CIDR（例 [\"203.0.113.0/24\"]）。空なら制限しない。指定すると WAF の Web ACL を作る（料金が掛かる）"
  type        = list(string)
  default     = []
}

variable "tags" {
  description = "付けるタグ"
  type        = map(string)
  default     = { app = "genpin" }
}
