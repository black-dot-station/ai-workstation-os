@{
    Name        = 'Turn Off Search Indexing for the AI Search'
    # Custom build: the AI suite's meaning search (aisearch) replaces Windows Search indexing,
    # so the indexer is turned off through its toggle. Only features the AI suite replaces are
    # turned off by this build; everything else stays as Atlas sets it.
    Description = 'Turns off Windows Search indexing through its toggle; the AI suite''s meaning search replaces it. Searching file contents from Start and File Explorer becomes slower.'
    Toggle      = @(
        @{ Name = 'Indexing'; State = 'Disable' }
    )
}
