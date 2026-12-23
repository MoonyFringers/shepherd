# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only


def test_public_exports_remain_importable() -> None:
    import plugin
    import plugin.api
    import remote
    import tls
    from plugin import ShepherdPlugin
    from plugin.api import RemoteBackend as PluginRemoteBackend
    from remote import (
        FTPBackend,
        RegistryBackend,
        RemoteBackend,
        RemoteMng,
        SFTPBackend,
    )
    from remote.ftp_backend import FTPBackend as FTPImplementation
    from remote.registry_backend import (
        RegistryBackend as RegistryImplementation,
    )
    from remote.sftp_backend import SFTPBackend as SFTPImplementation
    from tls import (
        CaInfo,
        CaNotInitializedError,
        CertificateAuthorityMng,
        LeafCert,
        TlsError,
    )
    from tls.cert import CaNotInitializedError as ImplementationError

    assert FTPBackend is FTPImplementation
    assert SFTPBackend is SFTPImplementation
    assert RegistryBackend is RegistryImplementation
    assert PluginRemoteBackend is RemoteBackend
    assert issubclass(CaNotInitializedError, TlsError)
    assert CaNotInitializedError is ImplementationError
    assert all(
        (RemoteMng, ShepherdPlugin, CaInfo, CertificateAuthorityMng, LeafCert)
    )

    for module in (plugin, remote, tls):
        for name in module.__all__:
            assert getattr(module, name) is not None
    assert plugin.api.ShepherdPlugin is ShepherdPlugin

    for module, names in (
        (remote, ["ftp_backend", "sftp_backend", "registry_backend"]),
        (tls, ["cert"]),
    ):
        for name in names:
            # Whatever imported it before, the package itself must offer it.
            assert module.__getattr__(name) is getattr(module, name)

    for module in (remote, tls):
        assert not hasattr(module, "missing")

    class CustomBackend(RemoteBackend):
        pass

    class CustomPlugin(ShepherdPlugin):
        pass

    assert issubclass(CustomBackend, RemoteBackend)
    assert issubclass(CustomPlugin, ShepherdPlugin)
