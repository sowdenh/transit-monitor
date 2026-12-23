# Moving it to a cloud

This is a plan. The project has only run on one computer, not in a cloud account.

| Local part | Azure | AWS | Google Cloud |
| --- | --- | --- | --- |
| kind cluster | AKS | EKS | GKE |
| Image on this computer | Container Registry | ECR | Artifact Registry |
| PostgreSQL pod | Database for PostgreSQL | RDS for PostgreSQL | Cloud SQL |
| Azurite | Blob Storage | S3 | Cloud Storage |
| Prometheus | Azure Monitor | CloudWatch, or managed Prometheus | Cloud Monitoring |
| Kubernetes Secret | Key Vault | Secrets Manager | Secret Manager |

## What would change for Azure

1. **Image:** push it to a registry with a tag for each release, not `local`.
2. **Database:** use the managed service and delete `k8s/postgres.yaml`. It handles
   failover, updates and restoring to a chosen minute.
3. **Backups:** use a real storage account, in another region, with a rule that
   blocks early deletion. Keep the nightly export as a second copy.
4. **Sign-in:** use workload identity, so no storage key exists to leak.
5. **Web traffic:** replace the NodePort with an ingress and HTTPS.
6. **Alerts:** send the Prometheus rules to whoever is on call.

Only the blob code is specific to Azure. AWS or Google Cloud would need a small
class like `BlobStore` in `transit_monitor/backup.py`.

Cloud services cost money while they run, even when idle. Set a budget alert
before creating anything, and delete the resource group when you finish.
