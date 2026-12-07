output "username" {
  value = aws_db_instance.this.username
}

output "port" {
  value = aws_db_instance.this.port
}

# How long the backups hold what was deleted: the API tells it to a person
# about to delete an org or an account.
output "backup_retention_days" {
  value = aws_db_instance.this.backup_retention_period
}

output "db_name" {
  value = aws_db_instance.this.db_name
}

output "address" {
  value = aws_db_instance.this.address
}

output "arn" {
  value = aws_db_instance.this.arn
}

output "identifier" {
  description = "The instance identifier, the dimension its CloudWatch metrics carry."
  value       = aws_db_instance.this.identifier
}

output "resource_id" {
  description = "The instance's resource id, which a replacement changes and a restore under the same identifier changes too: the migration runs again on a new database."
  value       = aws_db_instance.this.resource_id
}
