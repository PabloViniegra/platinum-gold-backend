(() => {
  'use strict';

  const FLOWS = {
    all: {
      summary:
        'Arquitectura serverless privada: Lambda en contenedores dual-stack IPv6 detrás de CloudFront + OAC SigV4, RDS PostgreSQL 17 privado y sin NAT Gateway.',
    },
    api: {
      summary:
        'Tráfico API: Cliente HTTPS → CloudFront (Cache 30s por X-API-Key + query, firma SigV4) → Function URL IAM → Lambda Api → RDS (catalog_api) y Clerk vía Egress-Only IGW.',
    },
    ingest: {
      summary:
        'Ingesta diaria (04:00 UTC): EventBridge Scheduler → Lambda Ingest (512 MB, 840s) → descarga items.json desde S3 + credenciales SSM → upsert en RDS (catalog_owner).',
    },
    cicd: {
      summary:
        'Despliegue CI/CD en main: GitHub Actions (OIDC) → build/push de imágenes inmutables a ECR → CloudFormation stacks → migrate + ingest → verificación GET /health/ready.',
    },
    security: {
      summary:
        'Seguridad y Red: VPC dual-stack sin NAT, SG Functions → SG DatabaseAccess (5432), Function URL con AWS_IAM + OAC SigV4, S3 solo TLS, SSM SecureString y Permissions Boundary.',
    },
  };

  const NODES = {
    clients: {
      kicker: 'Externo · Clientes',
      title: 'Consumidores API / Frontend',
      source: 'docs/api-frontend-guide.md · infra/aws.yaml',
      description:
        'Aplicaciones cliente que consultan el catálogo vía HTTPS exclusivamente mediante métodos GET y HEAD autenticados con la cabecera X-API-Key.',
      specs: [
        ['Protocolo', 'HTTPS (viewer-only)'],
        ['Métodos permitidos', 'GET, HEAD'],
        ['Autenticación', 'Header X-API-Key (validado con Clerk)'],
        ['Compresión', 'Gzip y Brotli en CloudFront'],
      ],
      notes: [
        'El acceso directo sin firmar a la Lambda Function URL es rechazado por IAM.',
        'La revocación de una clave puede tardar hasta 30 segundos en propagarse por la caché de borde.',
      ],
      flows: ['all', 'api'],
    },
    cloudfront: {
      kicker: 'AWS::CloudFront::Distribution',
      title: 'Distribution + Cache + Signing (OAC)',
      source: 'infra/aws.yaml (L284-L340)',
      description:
        'Distribución global CloudFront (PriceClass_100, IPv6) que actúa como único punto de entrada público, cachea respuestas válidas del catálogo y firma cada petición al origen con SigV4.',
      specs: [
        ['Recursos CFN', 'Distribution, Cache, Signing'],
        ['Price Class', 'PriceClass_100 · IPv6 habilitado'],
        ['Cache Policy', 'MinTTL 0 · DefaultTTL 0 · MaxTTL 30s'],
        ['Cache Key', 'Header X-API-Key + QueryStrings (sin cookies)'],
        ['OAC', 'OriginType: lambda · SigV4 (always)'],
        ['Errores 4xx/5xx', 'ErrorCachingMinTTL: 0 (no cachea errores)'],
      ],
      notes: [
        'Aísla credenciales y consultas en la clave de caché para evitar fugas entre API keys.',
        'Exige TLSv1.2 hacia el origen y HTTPS-only hacia el cliente.',
      ],
      flows: ['all', 'api', 'security'],
    },
    'fn-url': {
      kicker: 'AWS::Lambda::Url + Permission',
      title: 'Lambda Function URL (AWS_IAM)',
      source: 'infra/aws.yaml (L279-L356)',
      description:
        'Endpoint HTTPS nativo de la Lambda Api protegido con AuthType AWS_IAM. Dos políticas de recurso (InvokeUrl e InvokeApi) restringen la invocación exclusivamente a esta distribución de CloudFront.',
      specs: [
        ['Recursos CFN', 'Url, InvokeUrl, InvokeApi'],
        ['AuthType', 'AWS_IAM'],
        ['Principal', 'cloudfront.amazonaws.com'],
        ['Condición', 'SourceArn == Distribution ARN'],
      ],
      notes: [
        'Elimina la necesidad de API Gateway reduciendo coste y latencia.',
        'Bloquea cualquier tráfico directo que intente saltar CloudFront.',
      ],
      flows: ['all', 'api', 'security'],
    },
    clerk: {
      kicker: 'Servicio Externo · Auth',
      title: 'Clerk Auth API',
      source: 'scripts/aws_runtime.py · infra/aws.yaml',
      description:
        'Proveedor externo de autenticación usado por la Lambda Api para verificar API keys. Se accede por HTTPS sobre IPv6 a través del Egress-Only Internet Gateway.',
      specs: [
        ['Protocolo', 'HTTPS (TCP 443) vía IPv6'],
        ['Secreto', '/platinum-gold/CLERK_SECRET_KEY (SSM)'],
        ['Ruta de salida', 'VPC → Egress-Only IGW (Outbound)'],
      ],
      notes: [
        'La clave de Clerk se carga desde SSM en el cold start de la Lambda Api.',
      ],
      flows: ['all', 'api', 'security'],
    },
    'lambda-api': {
      kicker: 'AWS::Lambda::Function',
      title: 'Api (FastAPI + AWS Lambda Web Adapter)',
      source: 'infra/aws.yaml (L152-L191) · Dockerfile',
      description:
        'Función Lambda basada en imagen de contenedor (Python 3.13 + Uvicorn + AWS Lambda Web Adapter 1.1.0 en puerto 8080) desplegada en subredes privadas dual-stack.',
      specs: [
        ['Memoria / Timeout', '256 MB · 25s'],
        ['Runtime / Target', 'python:3.13 + LWA 1.1.0 (target: api)'],
        ['Readiness Check', 'GET /health (puerto 8080)'],
        ['Red', 'Subredes First + Second (Dual-Stack IPv6)'],
        ['Security Group', 'Functions (egress 443 ::/0, 5432 VPC)'],
        ['Rol IAM', 'ApiRole (con PlatinumGoldRuntimeBoundary)'],
        ['Usuario PostgreSQL', 'catalog_api (solo lectura catálogo + rate_limits)'],
      ],
      notes: [
        'Usa AWS_USE_DUALSTACK_ENDPOINT=true y carga DATABASE_URL + CLERK_SECRET_KEY desde SSM en arranque.',
        'Incluye el bundle TLS global de RDS en el truststore del contenedor.',
      ],
      flows: ['all', 'api', 'cicd', 'security'],
    },
    'lambda-ingest': {
      kicker: 'AWS::Lambda::Function',
      title: 'Ingest (Migraciones Alembic + Batch)',
      source: 'infra/aws.yaml (L197-L240) · scripts/aws_runtime.py',
      description:
        'Función Lambda en contenedor (target ingest) que ejecuta migraciones Alembic + configuración del rol catalog_api (action: migrate) e ingesta del snapshot desde S3 (action: ingest).',
      specs: [
        ['Memoria / Timeout', '512 MB · 840s (14 min)'],
        ['Handler', 'scripts.aws_runtime.handler'],
        ['Acciones', '{"action":"migrate"} | {"action":"ingest"}'],
        ['Red', 'Subredes First + Second (Dual-Stack IPv6)'],
        ['Security Group', 'Functions'],
        ['Rol IAM', 'IngestRole (SSM + s3:GetObject items.json)'],
        ['Usuario PostgreSQL', 'catalog_owner'],
      ],
      notes: [
        'Valida el tamaño máximo (MAX_SNAPSHOT_BYTES) y el esquema antes de publicar en PostgreSQL.',
        'Sanea los errores lanzados para no filtrar secretos ni detalles internos en la respuesta.',
      ],
      flows: ['all', 'ingest', 'cicd', 'security'],
    },
    rds: {
      kicker: 'AWS::RDS::DBInstance',
      title: 'Database (PostgreSQL 17 Privado)',
      source: 'infra/aws.yaml (L80-L120)',
      description:
        'Instancia RDS PostgreSQL 17 privada dentro de DatabaseSubnets (First y Second), accesible únicamente por TCP 5432 desde el Security Group Functions.',
      specs: [
        ['Motor / Clase', 'PostgreSQL 17 · db.t4g.micro'],
        ['Almacenamiento', '20 GiB gp3 · Cifrado en reposo'],
        ['Base de datos', 'platinumgold (master: catalog_owner)'],
        ['Disponibilidad', 'Single-AZ · PubliclyAccessible: false'],
        ['Backups', 'Retención 1 día · Snapshot al eliminar/reemplazar'],
        ['Security Group', 'DatabaseAccess (Ingress 5432 solo desde Functions)'],
      ],
      notes: [
        'Password maestro resuelto dinámicamente vía {{resolve:ssm-secure:/platinum-gold/MASTER_PASSWORD}}.',
        'Sin Performance Insights ni Enhanced Monitoring para mantener costes mínimos.',
      ],
      flows: ['all', 'api', 'ingest', 'security'],
    },
    'egress-igw': {
      kicker: 'AWS::EC2::EgressOnlyInternetGateway',
      title: 'Outbound (Egress-Only IGW IPv6)',
      source: 'infra/aws.yaml (L16-L71)',
      description:
        'Puerta de salida exclusiva para tráfico IPv6 (ruta ::/0 en Routes) asociada a las subredes privadas First (10.74.0.0/24) y Second (10.74.1.0/24). Permite conexiones salientes sin aceptar tráfico entrante desde Internet.',
      specs: [
        ['VPC', 'Network (10.74.0.0/16 + Amazon IPv6 CIDR)'],
        ['Subredes', 'First (AZ-a) y Second (AZ-b), ambas dual-stack'],
        ['Ruta', 'InternetRoute: ::/0 → Outbound'],
        ['Coste NAT', '$0 (sin NAT Gateway)'],
      ],
      notes: [
        'Habilita la salida HTTPS IPv6 hacia endpoints dual-stack de SSM, S3 y hacia Clerk.',
      ],
      flows: ['all', 'api', 'ingest', 'security'],
    },
    s3: {
      kicker: 'AWS::S3::Bucket + BucketPolicy',
      title: 'Snapshots (items.json)',
      source: 'infra/aws.yaml (L121-L151)',
      description:
        'Bucket S3 privado con versionado y cifrado SSE-AES256 donde se almacena el snapshot del catálogo (items.json) que consume la Lambda Ingest.',
      specs: [
        ['Acceso público', 'Bloqueado completamente (4 flags)'],
        ['Cifrado', 'SSE-AES256 por defecto'],
        ['Versionado', 'Habilitado · Expiración no actuales: 7 días'],
        ['Bucket Policy', 'RequireHttps (Deny si aws:SecureTransport=false)'],
        ['Retención', 'DeletionPolicy & UpdateReplacePolicy: Retain'],
      ],
      notes: [
        'Solo IngestRole tiene permiso s3:GetObject limitado exclusivamente al objeto /items.json.',
      ],
      flows: ['all', 'ingest', 'cicd', 'security'],
    },
    ssm: {
      kicker: 'AWS Systems Manager Parameter Store',
      title: 'Parámetros /platinum-gold/*',
      source: 'infra/deploy.sh · infra/aws.yaml',
      description:
        'Almacén de secretos en tier Standard SecureString leído por CloudFormation y las funciones Lambda en tiempo de ejecución vía IPv6.',
      specs: [
        ['MASTER_PASSWORD', 'Usado por RDS en CloudFormation'],
        ['DATABASE_URL', 'Usado por Api y Ingest (migrate)'],
        ['INGEST_DATABASE_URL', 'Usado por Ingest (catalog_owner)'],
        ['CLERK_SECRET_KEY', 'Usado por Api (validación Clerk)'],
      ],
      notes: [
        'Cada Lambda solo puede leer exactamente los parámetros necesarios mediante políticas inline.',
      ],
      flows: ['all', 'api', 'ingest', 'cicd', 'security'],
    },
    scheduler: {
      kicker: 'AWS::Scheduler::Schedule',
      title: 'Daily (EventBridge Scheduler)',
      source: 'infra/aws.yaml (L246-L278)',
      description:
        'Programación diaria que invoca automáticamente la Lambda Ingest con {"action":"ingest"} usando SchedulerRole.',
      specs: [
        ['Expresión', 'cron(0 4 * * ? *) — 04:00 UTC'],
        ['Ventana flexible', 'OFF'],
        ['Estado inicial', 'DISABLED hasta superar /health/ready'],
        ['Reintentos', 'MaxRetryAttempts: 1 · MaxEventAge: 900s'],
        ['Rol IAM', 'SchedulerRole (condición aws:SourceAccount)'],
      ],
      notes: [
        'deploy.sh habilita la programación solo después de migrar, ingestar y verificar /health/ready.',
      ],
      flows: ['all', 'ingest'],
    },
    cloudwatch: {
      kicker: 'AWS::Logs::LogGroup',
      title: 'CloudWatch Logs (ApiLogs & IngestLogs)',
      source: 'infra/aws.yaml (L192-L196, L241-L245)',
      description:
        'Grupos de logs dedicados para ambas funciones Lambda con retención acotada a 7 días para controlar costes de almacenamiento.',
      specs: [
        ['Log Groups', '/aws/lambda/${Api} y /aws/lambda/${Ingest}'],
        ['Retención', '7 días'],
        ['Permisos', 'AWSLambdaVPCAccessExecutionRole'],
      ],
      notes: [
        'Uvicorn ejecuta con access_log=False; los logs se enfocan en eventos de aplicación y errores.',
      ],
      flows: ['all', 'api', 'ingest'],
    },
    iam: {
      kicker: 'AWS IAM · Least Privilege',
      title: 'PlatinumGoldRuntimeBoundary + 3 Roles',
      source: 'infra/aws.yaml · infra/README.md',
      description:
        'Política gestionada por el cliente aplicada como Permissions Boundary a los tres roles de aplicación (ApiRole, IngestRole, SchedulerRole) para acotar el techo máximo de permisos.',
      specs: [
        ['Boundary', 'policy/PlatinumGoldRuntimeBoundary'],
        ['ApiRole', 'VPC + Logs + SSM (DATABASE_URL, CLERK_SECRET_KEY)'],
        ['IngestRole', 'VPC + Logs + SSM (DB URLs) + S3 (items.json)'],
        ['SchedulerRole', 'lambda:InvokeFunction solo sobre Ingest'],
      ],
      notes: [
        'El rol de despliegue de GitHub Actions es independiente y autenticado vía OIDC con subject inmutable.',
      ],
      flows: ['all', 'security'],
    },
    github: {
      kicker: 'GitHub Actions · .github/workflows/ci.yml',
      title: 'CI & Deploy Pipeline (OIDC)',
      source: '.github/workflows/ci.yml · infra/README.md',
      description:
        'Ejecuta lint (Ruff), tipos (Pyright), tests unitarios y tests de integración con PostgreSQL 17. En push o dispatch en main asume un rol AWS vía OIDC y ejecuta deploy.sh --ci.',
      specs: [
        ['Jobs previos', 'quality (Python 3.13 + uv) e integration (PG 17)'],
        ['Autenticación AWS', 'OIDC (sts:AssumeRoleWithWebIdentity)'],
        ['Subject OIDC', 'repo:PabloViniegra@... ref:refs/heads/main'],
        ['Script', 'bash infra/deploy.sh --ci (timeout 60m)'],
      ],
      notes: [
        'No almacena claves estáticas de AWS en GitHub; usa tokens OIDC efímeros.',
      ],
      flows: ['all', 'cicd', 'security'],
    },
    cfn: {
      kicker: 'AWS CloudFormation · deploy.sh',
      title: 'Orquestación de Stacks',
      source: 'infra/deploy.sh · infra/aws.yaml · infra/registry.yaml',
      description:
        'Despliega primero el stack de registro (platinum-gold-registry) y luego el stack de aplicación (platinum-gold), crea URLs en SSM, lanza migrate/ingest y verifica GET /health/ready.',
      specs: [
        ['Stack Registro', 'platinum-gold-registry (infra/registry.yaml)'],
        ['Stack Aplicación', 'platinum-gold (infra/aws.yaml)'],
        ['Verificación', 'curl --fail --retry 4 $endpoint/health/ready'],
        ['Activación', 'Cambia ScheduleState a ENABLED tras pasar checks'],
      ],
      notes: [
        'Valida localmente el snapshot inicial antes de aprovisionar recursos.',
      ],
      flows: ['all', 'cicd'],
    },
    ecr: {
      kicker: 'AWS::ECR::Repository',
      title: 'Registry (Imágenes Inmutables)',
      source: 'infra/registry.yaml',
      description:
        'Repositorio privado de Amazon ECR con etiquetas inmutables que aloja las imágenes Docker linux/amd64 de los targets api e ingest.',
      specs: [
        ['Mutabilidad', 'IMMUTABLE (tags api-<hex> e ingest-<hex>)'],
        ['Lifecycle', 'Conserva 5 api-*, 5 ingest-*; expira untagged en 7d'],
        ['Plataforma', 'linux/amd64 (sin provenance ni SBOM)'],
        ['Retención', 'DeletionPolicy & UpdateReplacePolicy: Retain'],
      ],
      notes: [
        'Las Lambdas consumen imágenes directamente por URI con tag inmutable.',
      ],
      flows: ['all', 'cicd'],
    },
  };

  const EDGES = [
    {
      id: 'clients-cf',
      from: 'clients',
      to: 'cloudfront',
      fromAnchor: 'bottom',
      toAnchor: 'top',
      label: 'HTTPS + X-API-Key',
      flows: ['all', 'api'],
    },
    {
      id: 'cf-url',
      from: 'cloudfront',
      to: 'fn-url',
      fromAnchor: 'bottom',
      toAnchor: 'top',
      label: 'OAC SigV4',
      flows: ['all', 'api', 'security'],
    },
    {
      id: 'url-api',
      from: 'fn-url',
      to: 'lambda-api',
      fromAnchor: 'right',
      toAnchor: 'left',
      label: 'Invoke (IAM)',
      flows: ['all', 'api', 'security'],
    },
    {
      id: 'api-rds',
      from: 'lambda-api',
      to: 'rds',
      fromAnchor: 'bottom',
      toAnchor: 'top',
      label: 'TCP 5432 · catalog_api',
      flows: ['all', 'api', 'security'],
    },
    {
      id: 'ingest-rds',
      from: 'lambda-ingest',
      to: 'rds',
      fromAnchor: 'bottom',
      toAnchor: 'top',
      label: 'TCP 5432 · catalog_owner',
      flows: ['all', 'ingest', 'cicd', 'security'],
    },
    {
      id: 'api-egress',
      from: 'lambda-api',
      to: 'egress-igw',
      fromAnchor: 'bottom',
      toAnchor: 'top',
      label: 'IPv6 ::/0',
      dashed: true,
      flows: ['all', 'api', 'security'],
    },
    {
      id: 'ingest-egress',
      from: 'lambda-ingest',
      to: 'egress-igw',
      fromAnchor: 'bottom',
      toAnchor: 'top',
      label: 'IPv6 ::/0',
      dashed: true,
      flows: ['all', 'ingest', 'security'],
    },
    {
      id: 'egress-clerk',
      from: 'egress-igw',
      to: 'clerk',
      fromAnchor: 'left',
      toAnchor: 'right',
      label: 'HTTPS 443 (Clerk)',
      dashed: true,
      flows: ['all', 'api', 'security'],
    },
    {
      id: 'egress-ssm',
      from: 'egress-igw',
      to: 'ssm',
      fromAnchor: 'right',
      toAnchor: 'left',
      label: 'GetParameter (IPv6)',
      dashed: true,
      flows: ['all', 'api', 'ingest', 'security'],
    },
    {
      id: 'egress-s3',
      from: 'egress-igw',
      to: 's3',
      fromAnchor: 'right',
      toAnchor: 'left',
      label: 'GetObject items.json',
      dashed: true,
      flows: ['all', 'ingest', 'security'],
    },
    {
      id: 'scheduler-ingest',
      from: 'scheduler',
      to: 'lambda-ingest',
      fromAnchor: 'left',
      toAnchor: 'right',
      label: '04:00 UTC · ingest',
      flows: ['all', 'ingest'],
    },
    {
      id: 'ingest-cw',
      from: 'lambda-ingest',
      to: 'cloudwatch',
      fromAnchor: 'right',
      toAnchor: 'left',
      label: 'Logs (7d)',
      dashed: true,
      flows: ['all', 'api', 'ingest'],
    },
    {
      id: 'github-cfn',
      from: 'github',
      to: 'cfn',
      fromAnchor: 'right',
      toAnchor: 'left',
      label: 'OIDC + deploy.sh',
      flows: ['all', 'cicd', 'security'],
    },
    {
      id: 'cfn-ecr',
      from: 'cfn',
      to: 'ecr',
      fromAnchor: 'right',
      toAnchor: 'left',
      label: 'Build & Push',
      flows: ['all', 'cicd'],
    },
    {
      id: 'ecr-ingest',
      from: 'ecr',
      to: 'lambda-ingest',
      fromAnchor: 'top',
      toAnchor: 'bottom',
      label: 'Container Images',
      dashed: true,
      flows: ['all', 'cicd'],
    },
  ];

  const state = {
    flow: 'all',
    selectedNode: null,
    scale: 1,
    panX: 0,
    panY: 0,
    isPanning: false,
    panStartX: 0,
    panStartY: 0,
  };

  const viewport = document.getElementById('diagram-viewport');
  const stage = document.getElementById('canvas-stage');
  const edgesGroup = document.getElementById('edges-group');
  const labelsGroup = document.getElementById('labels-group');
  const flowSummary = document.getElementById('flow-summary');
  const zoomReadout = document.getElementById('zoom-level');
  const inspectorKicker = document.getElementById('inspector-kicker');
  const inspectorTitle = document.getElementById('inspector-title');
  const inspectorBody = document.getElementById('inspector-body');
  const inspectorClear = document.getElementById('inspector-clear');
  const themeToggle = document.getElementById('theme-toggle');

  const defaultInspectorHTML = inspectorBody.innerHTML;
  const nodeButtons = Array.from(document.querySelectorAll('[data-node]'));
  const flowButtons = Array.from(document.querySelectorAll('[data-flow]'));

  function getAnchorPoint(nodeId, anchor) {
    const el = document.getElementById(`node-${nodeId}`);
    if (!el) return null;
    const stageRect = stage.getBoundingClientRect();
    const rect = el.getBoundingClientRect();
    const left = (rect.left - stageRect.left) / state.scale;
    const top = (rect.top - stageRect.top) / state.scale;
    const width = rect.width / state.scale;
    const height = rect.height / state.scale;

    switch (anchor) {
      case 'top':
        return { x: left + width / 2, y: top };
      case 'bottom':
        return { x: left + width / 2, y: top + height };
      case 'left':
        return { x: left, y: top + height / 2 };
      case 'right':
        return { x: left + width, y: top + height / 2 };
      default:
        return { x: left + width / 2, y: top + height / 2 };
    }
  }

  function buildCurve(p1, p2, a1, a2) {
    const dx = Math.abs(p2.x - p1.x);
    const dy = Math.abs(p2.y - p1.y);
    const offset = Math.max(36, Math.min(110, Math.hypot(dx, dy) * 0.35));

    const ctrl = (p, anchor) => {
      if (anchor === 'top') return { x: p.x, y: p.y - offset };
      if (anchor === 'bottom') return { x: p.x, y: p.y + offset };
      if (anchor === 'left') return { x: p.x - offset, y: p.y };
      return { x: p.x + offset, y: p.y };
    };

    const c1 = ctrl(p1, a1);
    const c2 = ctrl(p2, a2);
    const d = `M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)} C ${c1.x.toFixed(1)} ${c1.y.toFixed(1)}, ${c2.x.toFixed(1)} ${c2.y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;

    // Cubic bezier midpoint at t = 0.5
    const midX = 0.125 * p1.x + 0.375 * c1.x + 0.375 * c2.x + 0.125 * p2.x;
    const midY = 0.125 * p1.y + 0.375 * c1.y + 0.375 * c2.y + 0.125 * p2.y;

    return { d, midX, midY };
  }

  function isEdgeActive(edge) {
    if (state.selectedNode) {
      return edge.from === state.selectedNode || edge.to === state.selectedNode;
    }
    if (state.flow === 'all') return true;
    return edge.flows.includes(state.flow);
  }

  function isNodeActive(nodeId) {
    if (state.selectedNode) {
      if (nodeId === state.selectedNode) return true;
      return EDGES.some(
        (e) =>
          (e.from === state.selectedNode && e.to === nodeId) ||
          (e.to === state.selectedNode && e.from === nodeId)
      );
    }
    if (state.flow === 'all') return true;
    const node = NODES[nodeId];
    return Boolean(node && node.flows.includes(state.flow));
  }

  function renderEdges() {
    const svgNS = 'http://www.w3.org/2000/svg';
    edgesGroup.textContent = '';
    labelsGroup.textContent = '';

    const isFiltered = state.flow !== 'all' || Boolean(state.selectedNode);

    EDGES.forEach((edge) => {
      const p1 = getAnchorPoint(edge.from, edge.fromAnchor);
      const p2 = getAnchorPoint(edge.to, edge.toAnchor);
      if (!p1 || !p2) return;

      const { d, midX, midY } = buildCurve(p1, p2, edge.fromAnchor, edge.toAnchor);
      const active = isEdgeActive(edge);

      const path = document.createElementNS(svgNS, 'path');
      path.setAttribute('d', d);
      path.setAttribute('marker-end', 'url(#arrow-default)');
      path.classList.add('edge-path');
      if (edge.dashed) path.classList.add('is-dashed');
      if (isFiltered && !active) path.classList.add('is-dimmed');
      if (isFiltered && active) {
        path.classList.add('is-highlighted');
        path.classList.add('is-animated');
      }
      edgesGroup.appendChild(path);

      if (edge.label) {
        const g = document.createElementNS(svgNS, 'g');
        g.classList.add('edge-label-group');
        if (isFiltered && !active) g.classList.add('is-dimmed');
        if (isFiltered && active) g.classList.add('is-highlighted');

        const approxWidth = edge.label.length * 6.4 + 12;
        const rect = document.createElementNS(svgNS, 'rect');
        rect.setAttribute('x', (midX - approxWidth / 2).toFixed(1));
        rect.setAttribute('y', (midY - 9).toFixed(1));
        rect.setAttribute('width', approxWidth.toFixed(1));
        rect.setAttribute('height', '18');
        rect.classList.add('edge-label-bg');

        const text = document.createElementNS(svgNS, 'text');
        text.setAttribute('x', midX.toFixed(1));
        text.setAttribute('y', midY.toFixed(1));
        text.classList.add('edge-label-text');
        text.textContent = edge.label;

        g.appendChild(rect);
        g.appendChild(text);
        labelsGroup.appendChild(g);
      }
    });
  }

  function updateNodeStates() {
    nodeButtons.forEach((btn) => {
      const id = btn.dataset.node;
      const active = isNodeActive(id);
      const selected = state.selectedNode === id;
      btn.classList.toggle('is-selected', selected);
      btn.classList.toggle('is-dimmed', !active);
      btn.setAttribute('aria-pressed', String(selected));
    });
  }

  function escapeHTML(str) {
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function renderInspector() {
    if (!state.selectedNode) {
      inspectorKicker.textContent = 'Resumen de arquitectura';
      inspectorTitle.textContent = 'Selecciona un recurso';
      inspectorClear.hidden = true;
      inspectorBody.innerHTML = defaultInspectorHTML;
      return;
    }

    const node = NODES[state.selectedNode];
    if (!node) return;

    inspectorKicker.textContent = node.kicker;
    inspectorTitle.textContent = node.title;
    inspectorClear.hidden = false;

    const specsHTML = node.specs
      .map(([k, v]) => `<div><dt>${escapeHTML(k)}</dt><dd>${escapeHTML(v)}</dd></div>`)
      .join('');

    const notesHTML = node.notes
      .map((item) => `<li>${escapeHTML(item)}</li>`)
      .join('');

    const related = EDGES.filter(
      (e) => e.from === state.selectedNode || e.to === state.selectedNode
    );

    const connHTML = related
      .map((edge) => {
        const outgoing = edge.from === state.selectedNode;
        const targetId = outgoing ? edge.to : edge.from;
        const targetTitle = NODES[targetId]?.title || targetId;
        const dir = outgoing ? `Salida → ${edge.label}` : `Entrada ← ${edge.label}`;
        return `
          <li>
            <button type="button" class="conn-btn" data-jump="${escapeHTML(targetId)}">
              <strong>${escapeHTML(targetTitle)}</strong>
              <span class="conn-dir">${escapeHTML(dir)}</span>
            </button>
          </li>
        `;
      })
      .join('');

    inspectorBody.innerHTML = `
      <span class="source-tag">Fuente: ${escapeHTML(node.source)}</span>
      <p class="inspector-desc">${escapeHTML(node.description)}</p>

      <section class="spec-section">
        <h3>Especificación técnica</h3>
        <dl class="kv-list">${specsHTML}</dl>
      </section>

      <section class="spec-section">
        <h3>Notas de arquitectura</h3>
        <ul class="spec-list">${notesHTML}</ul>
      </section>

      <section class="spec-section">
        <h3>Conexiones (${related.length})</h3>
        <ul class="conn-list">${connHTML}</ul>
      </section>
    `;

    inspectorBody.querySelectorAll('[data-jump]').forEach((btn) => {
      btn.addEventListener('click', () => {
        selectNode(btn.dataset.jump);
      });
    });
  }

  function selectNode(nodeId) {
    state.selectedNode = state.selectedNode === nodeId ? null : nodeId;
    updateNodeStates();
    renderEdges();
    renderInspector();
  }

  function setFlow(flowId) {
    if (!FLOWS[flowId]) return;
    state.flow = flowId;
    state.selectedNode = null;
    flowButtons.forEach((btn) => {
      const active = btn.dataset.flow === flowId;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', String(active));
    });
    flowSummary.textContent = FLOWS[flowId].summary;
    updateNodeStates();
    renderEdges();
    renderInspector();
  }

  function applyTransform() {
    stage.style.transform = `translate(${state.panX}px, ${state.panY}px) scale(${state.scale})`;
    zoomReadout.textContent = `${Math.round(state.scale * 100)}%`;
  }

  function setZoom(nextScale) {
    state.scale = Math.max(0.55, Math.min(1.6, Number(nextScale.toFixed(2))));
    applyTransform();
  }

  function fitToViewport() {
    state.scale = 1;
    state.panX = 0;
    state.panY = 0;
    applyTransform();

    const vw = viewport.clientWidth - 24;
    const vh = viewport.clientHeight - 72;
    const sw = stage.scrollWidth;
    const sh = stage.scrollHeight;

    if (sw > 0 && sh > 0) {
      const fit = Math.min(1, vw / sw, vh / sh);
      state.scale = Math.max(0.55, Number(fit.toFixed(2)));
      state.panX = Math.max(0, Math.round((viewport.clientWidth - sw * state.scale) / 2));
      state.panY = 0;
      applyTransform();
    }
    renderEdges();
  }

  // Event listeners
  nodeButtons.forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      selectNode(btn.dataset.node);
    });
  });

  flowButtons.forEach((btn) => {
    btn.addEventListener('click', () => setFlow(btn.dataset.flow));
  });

  inspectorClear.addEventListener('click', () => {
    state.selectedNode = null;
    updateNodeStates();
    renderEdges();
    renderInspector();
  });

  document.getElementById('zoom-in').addEventListener('click', () => setZoom(state.scale + 0.1));
  document.getElementById('zoom-out').addEventListener('click', () => setZoom(state.scale - 0.1));
  document.getElementById('zoom-reset').addEventListener('click', fitToViewport);

  themeToggle.addEventListener('click', () => {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    document.documentElement.setAttribute('data-theme', isDark ? 'light' : 'dark');
    themeToggle.setAttribute('aria-pressed', String(!isDark));
    themeToggle.textContent = isDark ? 'Tema oscuro' : 'Tema claro';
  });

  // Pan with mouse drag on canvas background
  viewport.addEventListener('pointerdown', (e) => {
    if (e.target.closest('button') || e.target.closest('.canvas-legend')) return;
    state.isPanning = true;
    state.panStartX = e.clientX - state.panX;
    state.panStartY = e.clientY - state.panY;
    viewport.classList.add('is-panning');
    viewport.setPointerCapture(e.pointerId);
  });

  viewport.addEventListener('pointermove', (e) => {
    if (!state.isPanning) return;
    state.panX = e.clientX - state.panStartX;
    state.panY = e.clientY - state.panStartY;
    applyTransform();
  });

  const endPan = () => {
    if (!state.isPanning) return;
    state.isPanning = false;
    viewport.classList.remove('is-panning');
  };
  viewport.addEventListener('pointerup', endPan);
  viewport.addEventListener('pointercancel', endPan);

  // Wheel zoom with Ctrl/Meta
  viewport.addEventListener(
    'wheel',
    (e) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.08 : -0.08;
      setZoom(state.scale + delta);
    },
    { passive: false }
  );

  // Keyboard shortcuts
  document.addEventListener('keydown', (e) => {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
    const flowKeys = { '1': 'all', '2': 'api', '3': 'ingest', '4': 'cicd', '5': 'security' };
    if (flowKeys[e.key]) {
      setFlow(flowKeys[e.key]);
    } else if (e.key === '+' || e.key === '=') {
      setZoom(state.scale + 0.1);
    } else if (e.key === '-') {
      setZoom(state.scale - 0.1);
    } else if (e.key === '0') {
      fitToViewport();
    } else if (e.key === 'Escape' && state.selectedNode) {
      state.selectedNode = null;
      updateNodeStates();
      renderEdges();
      renderInspector();
    }
  });

  window.addEventListener('resize', () => {
    window.requestAnimationFrame(renderEdges);
  });

  // Initial render
  window.requestAnimationFrame(() => {
    fitToViewport();
    updateNodeStates();
  });
})();
