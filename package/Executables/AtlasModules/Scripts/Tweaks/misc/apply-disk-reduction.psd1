@{
    Name        = 'Reduce Disk Use for an AI Workstation'
    # Custom build: frees the disk space the local AI models take (about 10 GB in Ollama)
    # from parts the AI suite replaces. Hibernation, which frees
    # the most (hiberfil.sys, about 40% of RAM), is the 'disable-hibernation' option.
    Description = 'Turns off System Restore, deletes the Windows Search index (the AI suite searches files instead), removes Windows'' own text recognition data (OCR; the AI suite reads text on screen instead), removes superseded Windows updates so installed updates can no longer be uninstalled, and compresses Windows files (CompactOS).'
    # System Restore off through Atlas's own toggle (its policy), so no new restore points
    # take disk space. Existing ones are left to Atlas's install cleanup, which keeps them
    # only while Atlas Manager still needs them to put Windows Update settings back.
    Toggle      = @(
        @{ Name = 'SystemRestore'; State = 'Disable' }
    )
    Script      = 'apply-disk-reduction.ps1'
}
