# Staging: the smaller environment, and `main`. The graph is
# ../../modules/environment; this call is the parameter set that makes it
# staging. A new environment is another root like this one, never a copy of
# the graph.

module "environment" {
  source    = "../../modules/environment"
  providers = { aws = aws, aws.us_east_1 = aws.us_east_1 }

  region      = var.region
  environment = var.environment

  # What the deploy workflow passes per run.
  api_image         = var.api_image
  maintenance_image = var.maintenance_image
  api_domain_name   = var.api_domain_name
  app_domain_name   = var.app_domain_name
  site_domain_name  = var.site_domain_name
  cors_origins      = var.cors_origins
  # The Acme App application of this environment's WorkOS environment
  # (variables.tf). A client id is public; the application's own API key is
  # its secret.
  workos_client_id = var.workos_client_id
  # Acme Operators, the operators' own application, in an environment of
  # its own (ADR 0109).
  workos_operators_client_id = var.workos_operators_client_id
  portal_sentry_dsn          = var.portal_sentry_dsn
  # Every flag reads its default until LaunchDarkly's SDK key is in the
  # secret store; then this becomes "launchdarkly"
  # (docs/runbooks/providers/launchdarkly.md).
  flags_backend = "none"

  # Scale: size XS (deployment/cloud/README.md prices every size).
  # Everything below is what makes this environment the smaller one. The
  # pool is sized to the instance at the autoscaling ceilings, so the flip
  # below is safe: a db.t4g.micro takes about 80 connections, and
  # (2 x 2 API + 1 worker) x 2 pools x 6, plus 2 x 2 API x 2 pools x 1
  # reserved for a holder's calls, + 8 for the one-off tasks is 76.
  # The API task has half a vCPU, and the 1 GB Fargate requires at that
  # size: the collector sidecar shares its CPU, and a page load's reads
  # arrive together.
  vpc_cidr                     = "10.10.0.0/16"
  bucket_prefix                = "acme-staging"
  database_instance_class      = "db.t4g.micro"
  database_multi_az            = false
  database_deletion_protection = false
  database_pool_size           = 6
  database_pool_reserve        = 1
  cache_node_type              = "cache.t4g.micro"
  cache_node_count             = 1
  api_desired_count            = 1
  api_cpu                      = 512
  api_memory                   = 1024
  maintenance_desired_count    = 1
  maintenance_cpu              = 256
  maintenance_memory           = 512

  # Operations. `autoscaling_enabled` is the one flip: every lever below it
  # is on, so true scales the whole environment, and the flip is a pull
  # request a person reads. Off by default because an unattended scale-out
  # is a bill nobody approved. Each lever's floor is the desired count above.
  alarm_email             = var.alarm_email
  autoscaling_enabled     = false
  api_autoscaling         = { max = 2 }
  maintenance_autoscaling = { max = 1 }
  destroyable             = var.destroyable
}
