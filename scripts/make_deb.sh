#!/bin/bash
# make_deb.sh - Automates the creation of the z-sort Debian package.

# Configuration
PKG_NAME="z-sort"
VERSION="1.0.0"
ARCH="amd64"
PKG_DIR="${PKG_NAME}_${VERSION}_${ARCH}"

echo "🔨 Building Debian Package Structure: $PKG_DIR"

# Clean any existing build folder
rm -rf "$PKG_DIR"
mkdir -p "$PKG_DIR/DEBIAN"
mkdir -p "$PKG_DIR/usr/bin"
mkdir -p "$PKG_DIR/usr/share/applications"
mkdir -p "$PKG_DIR/usr/share/icons/hicolor/256x256/apps"

# 1. Create Control File (Metadata)
cat <<EOF > "$PKG_DIR/DEBIAN/control"
Package: $PKG_NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: Zeno
Description: The digital janitor that automatically organizes your files. 
 z-sort monitors your folders and cleans up the mess with a personality.
 Built by Zeno with a pixel heart.
EOF

# 2. Create Desktop Entry (App Menu Shortcut)
cat <<EOF > "$PKG_DIR/usr/share/applications/z-sort.desktop"
[Desktop Entry]
Name=z-sort
Comment=Automatic File Organization
Exec=/usr/bin/z-sort
Icon=z-sort
Terminal=false
Type=Application
Categories=Utility;System;
EOF

# 3. Copy Assets
# Copy the compiled binary (MUST be already built in dist/)
if [ -f "./dist/z-sort" ]; then
    cp "./dist/z-sort" "$PKG_DIR/usr/bin/"
    chmod +x "$PKG_DIR/usr/bin/z-sort"
else
    echo "❌ Error: dist/z-sort binary not found. Run 'pyinstaller z_sort.spec' first."
    exit 1
fi

# Copy the high-res icon
if [ -f "assets/z_sort.png" ]; then
    cp "assets/z_sort.png" "$PKG_DIR/usr/share/icons/hicolor/256x256/apps/z-sort.png"
else
    echo "⚠️ Warning: assets/z_sort.png not found. App icon might be missing."
fi

# 4. Set Permissions
chmod 755 "$PKG_DIR/DEBIAN"
chmod 644 "$PKG_DIR/DEBIAN/control"

# 5. Build the final .deb package
echo "📦 Generating the .deb package..."
dpkg-deb --build "$PKG_DIR"

# Cleanup
rm -rf "$PKG_DIR"

echo "✅ Success! Final package: ${PKG_DIR}.deb"
