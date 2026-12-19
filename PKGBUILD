# Maintainer: Manu <manuety@github.com>
pkgname=chatui
pkgver=f591372
pkgrel=1
pkgdesc="Zero-config LAN/hotspot real-time terminal chat with image preview"
arch=('any')
url="https://github.com/manuety/lan-chat-tui"
license=('MIT')
depends=('python' 'python-textual' 'python-rich' 'python-pillow')
optdepends=('python-zeroconf: mDNS discovery support')
makedepends=('git' 'python-build' 'python-installer' 'python-setuptools')
source=("git+https://github.com/manuety/lan-chat-tui.git")
sha256sums=('SKIP')

pkgver() {
  cd "lan-chat-tui"
  git describe --tags --always | sed 's/^v//;s/-/+/g'
}

build() {
  cd "lan-chat-tui"
  python -m build --wheel --no-isolation
}

package() {
  cd "lan-chat-tui"
  python -m installer --destdir="$pkgdir" dist/*.whl
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
