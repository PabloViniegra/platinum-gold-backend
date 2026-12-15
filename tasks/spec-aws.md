# Migración AWS

Conservar FastAPI, PostgreSQL, Alembic y la publicación transaccional. Servir GET/HEAD vía CloudFront y Function URL con OAC. Eliminar Redis del arranque, las lecturas, la comprobación de disponibilidad y el CLI. Nunca cachear errores, salud o resultados aleatorios.

Dos Lambda bajo demanda en subredes privadas duales, sin NAT de pago. RDS PostgreSQL 17 cifrado, db.t4g.micro, 20 GiB gp3, Single-AZ, sin Performance Insights. SSM Standard SecureString, CloudWatch con retención acotada y ECR. El lote programado debe admitir ejecución manual, durar como máximo 840 s y fallar si falta el snapshot real. Conservar los datos de origen y excluir secretos de imágenes y logs.

CloudFront separa claves y consultas durante 30 segundos. Solo las peticiones al origen consumen cuota de PostgreSQL y pasan por Clerk. El lote lee items.json de un bucket S3 privado.
