// obo-poc-sa addition: private networking so the MCP server can reach storage accounts whose public network
// access is disabled (enforced in this tenant by the MCAPSGov 'StorageAccount_PublicNetwork_Modify' policy).
// The Container Apps environment egresses through this VNet; storage accounts get Blob private endpoints in
// the 'private-endpoints' subnet and resolve via the linked privatelink.blob DNS zone.

@description('Location for all resources')
param location string = resourceGroup().location

@description('Name prefix')
param name string

param addressPrefix string = '10.60.0.0/16'
param acaSubnetPrefix string = '10.60.0.0/24'
param privateEndpointSubnetPrefix string = '10.60.1.0/24'

var blobDnsZoneName = 'privatelink.blob.${environment().suffixes.storage}'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${name}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: [addressPrefix] }
    subnets: [
      {
        name: 'aca'
        properties: {
          addressPrefix: acaSubnetPrefix
          // Workload-profiles environments require the subnet delegated to Microsoft.App/environments.
          delegations: [
            {
              name: 'aca-delegation'
              properties: { serviceName: 'Microsoft.App/environments' }
            }
          ]
        }
      }
      {
        name: 'private-endpoints'
        properties: {
          addressPrefix: privateEndpointSubnetPrefix
          privateEndpointNetworkPolicies: 'Disabled'
        }
      }
    ]
  }
}

resource blobDnsZone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: blobDnsZoneName
  location: 'global'
}

resource blobDnsZoneLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: blobDnsZone
  name: '${name}-vnet-link'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: { id: vnet.id }
  }
}

output vnetId string = vnet.id
output acaSubnetId string = vnet.properties.subnets[0].id
output privateEndpointSubnetId string = vnet.properties.subnets[1].id
output blobPrivateDnsZoneId string = blobDnsZone.id
