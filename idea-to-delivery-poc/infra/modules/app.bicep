// Container Apps environment, registry, Durable Task Scheduler, artifact storage, and the two apps:
//   api    - FastAPI workflow client (ingress, IP allow-list), scales out freely
//   worker - Durable Task worker running the Agent Framework workflow (no ingress)
param name string
param location string
param tags object
param foundryProjectEndpoint string
param modelDeploymentName string
param allowedIpRanges array
param containerImage string
param autoApproveGates string

var suffix = uniqueString(resourceGroup().id)
var taskHubName = 'idea2delivery'
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  blobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  durableTaskDataContributor: '0ad04412-c4d5-4796-b79c-f76d14c8d402'
  durableTaskWorker: '80d0d6b0-f522-40a4-8886-a5a11720c375'
}

// Separate identities so each app gets only what it needs. Only the worker can call Foundry.
resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${name}-api'
  location: location
  tags: tags
}

resource workerIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${name}-worker'
  location: location
  tags: tags
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${name}-${suffix}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acr${name}${suffix}'
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: false
  }
}

// Durable execution: checkpoints every workflow step, survives restarts, holds pending human requests.
resource scheduler 'Microsoft.DurableTask/schedulers@2025-11-01' = {
  name: 'dts-${name}-${suffix}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'Consumption' }
    // Network allow-list only; every call still needs an Entra ID token with a Durable Task role.
    ipAllowlist: ['0.0.0.0/0']
  }
}

resource taskHub 'Microsoft.DurableTask/schedulers/taskHubs@2025-11-01' = {
  parent: scheduler
  name: taskHubName
}

// Run artifacts (state.json, architecture.md, Jira payloads, handoffs, reply markers). Entra ID only.
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('st${name}${suffix}', 24)
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    defaultToOAuthAuthentication: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource runsContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'runs'
  properties: { publicAccess: 'None' }
}

var identityKeys = ['api', 'worker']

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for key in identityKeys: {
  name: guid(acr.id, key == 'api' ? apiIdentity.id : workerIdentity.id, roles.acrPull)
  scope: acr
  properties: {
    principalId: key == 'api' ? apiIdentity.properties.principalId : workerIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
  }
}]

resource blobAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for key in identityKeys: {
  name: guid(storage.id, key == 'api' ? apiIdentity.id : workerIdentity.id, roles.blobDataContributor)
  scope: storage
  properties: {
    principalId: key == 'api' ? apiIdentity.properties.principalId : workerIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobDataContributor)
  }
}]

// API: start runs, read status, raise human replies, rewind failed runs.
resource apiTaskHubAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(taskHub.id, apiIdentity.id, roles.durableTaskDataContributor)
  scope: taskHub
  properties: {
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.durableTaskDataContributor)
  }
}

// Worker: process orchestration and activity work items only.
resource workerTaskHubAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(taskHub.id, workerIdentity.id, roles.durableTaskWorker)
  scope: taskHub
  properties: {
    principalId: workerIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.durableTaskWorker)
  }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-${name}'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
  }
}

var commonEnv = [
  { name: 'DTS_ENDPOINT', value: scheduler.properties.endpoint }
  { name: 'DTS_TASKHUB', value: taskHub.name }
  { name: 'RUNS_STORAGE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
  { name: 'RUNS_STORAGE_CONTAINER', value: runsContainer.name }
]

resource apiApp 'Microsoft.App/containerApps@2024-03-01' = if (!empty(containerImage)) {
  name: 'ca-${name}-api'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${apiIdentity.id}': {} }
  }
  dependsOn: [acrPull, blobAccess, apiTaskHubAccess]
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: [for (cidr, i) in allowedIpRanges: {
          name: 'allow-${i}'
          action: 'Allow'
          ipAddressRange: cidr
        }]
      }
      registries: [
        { server: acr.properties.loginServer, identity: apiIdentity.id }
      ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: containerImage
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: concat(commonEnv, [
            { name: 'AZURE_CLIENT_ID', value: apiIdentity.properties.clientId }
          ])
          probes: [
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8000 }, periodSeconds: 30 }
            { type: 'Readiness', httpGet: { path: '/healthz', port: 8000 }, periodSeconds: 10 }
          ]
        }
      ]
      // Stateless: run state lives in Durable Task Scheduler and Blob Storage.
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
}

resource workerApp 'Microsoft.App/containerApps@2024-03-01' = if (!empty(containerImage)) {
  name: 'ca-${name}-worker'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${workerIdentity.id}': {} }
  }
  dependsOn: [acrPull, blobAccess, workerTaskHubAccess]
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      registries: [
        { server: acr.properties.loginServer, identity: workerIdentity.id }
      ]
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: containerImage
          command: ['python', 'worker.py']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(commonEnv, [
            { name: 'AZURE_CLIENT_ID', value: workerIdentity.properties.clientId }
            { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryProjectEndpoint }
            { name: 'FOUNDRY_MODEL_DEPLOYMENT_NAME', value: modelDeploymentName }
            { name: 'AUTO_APPROVE_GATES', value: autoApproveGates }
            { name: 'USE_MS_LEARN', value: 'true' }
          ])
        }
      ]
      // Always one worker listening. More replicas share the work; the scheduler gives each step to one.
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

output workerPrincipalId string = workerIdentity.properties.principalId
output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output apiAppName string = empty(containerImage) ? '' : apiApp.name
output appUrl string = empty(containerImage) ? '' : 'https://${apiApp!.properties.configuration.ingress.fqdn}'
output storageAccountName string = storage.name
output schedulerEndpoint string = scheduler.properties.endpoint
output taskHubDashboardUrl string = taskHub.properties.dashboardUrl
