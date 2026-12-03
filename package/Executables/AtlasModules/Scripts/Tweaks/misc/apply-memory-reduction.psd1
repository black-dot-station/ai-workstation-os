@{
    Name        = 'Apply Memory Reduction'
    # Custom build: turns off resident services and features through their toggles to lower
    # memory use. Each state is recorded, so the AtlasDesktop launchers can turn it back on.
    Description = 'Turns off SuperFetch (SysMain), Search indexing, Game Bar and fullscreen optimisations, Bluetooth, printing, the SMB client and network discovery through their toggles to reduce memory use. Bluetooth devices, printers, network shares and Windows Search stop working while these are off. Features that the AI setup chose to keep are turned back on by apply-ai-keep-plan.'
    Toggle      = @(
        @{ Name = 'SuperFetch'; State = 'Disable' }
        @{ Name = 'Indexing'; State = 'Disable' }
        @{ Name = 'FSOGameBar'; State = 'Disable' }
        @{ Name = 'Bluetooth'; State = 'Disable' }
        @{ Name = 'Printing'; State = 'Disable' }
        @{ Name = 'LanmanWorkstation'; State = 'Disable' }
        @{ Name = 'NetworkDiscovery'; State = 'Disable' }
    )
}
