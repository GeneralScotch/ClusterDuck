"""The ClusterDuck window."""


def main(argv=None):
    from .app import main as run  # imported late so the non-GUI helpers work without Tk

    return run(argv)
