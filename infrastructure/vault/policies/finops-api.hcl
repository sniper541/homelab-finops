path "database/creds/finops-api" {
  capabilities = ["read"]
}

path "finops/data/kafka" {
  capabilities = ["read"]
}

path "finops/data/owner-approved" {
  capabilities = ["read"]
}
