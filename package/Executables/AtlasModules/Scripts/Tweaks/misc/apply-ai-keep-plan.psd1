@{
    Name        = 'Keep What the AI Setup Kept'
    # Custom build: before Atlas changes anything, the AI setup (Start-Here.cmd) asks how the
    # PC is used and saves the features to keep in %ProgramData%\AtlasAI\plan.json. This runs
    # after the cuts and puts those back, so the PC is finished when the install restarts it.
    Description = 'Puts back the features the AI setup chose to keep before the install: Atlas toggles that this build turns off return to their Atlas default, services this build disables return to their Windows start type, and the hypervisor loads again if WSL2, Docker or Hyper-V was kept. Only items that this build turns off are accepted.'
    Script      = 'apply-ai-keep-plan.ps1'
}
