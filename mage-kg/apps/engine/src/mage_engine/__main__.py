from mage_engine.cli import main

# The guard matters: reload mode spawns server children that re-import the main module.
if __name__ == "__main__":
    main()
