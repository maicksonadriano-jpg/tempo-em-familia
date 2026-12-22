# Tempo em Família — instalação e empacotamento
PKG      := tempo-em-familia
APPID    := io.github.tempoemfamilia.TempoEmFamilia
VERSION  := $(shell sed -n '1s/^[^(]*(\([^)]*\)).*/\1/p' debian/changelog)
PREFIX   ?= /usr
DESTDIR  ?=
DATADIR  := $(DESTDIR)$(PREFIX)/share
BUILD    := build/deb
DEB      := dist/$(PKG)_$(VERSION)_all.deb

.PHONY: all install test validate deb clean

all: test

install:
	install -d $(DATADIR)/$(PKG)
	cp -r tempofamilia $(DATADIR)/$(PKG)/
	find $(DATADIR)/$(PKG) -name __pycache__ -prune -exec rm -rf {} +
	find $(DATADIR)/$(PKG) -type d -exec chmod 755 {} + -o -type f -exec chmod 644 {} +
	install -Dm755 bin/tempo-em-familia            $(DESTDIR)$(PREFIX)/bin/tempo-em-familia
	install -Dm755 bin/tempo-em-familia-status     $(DESTDIR)$(PREFIX)/bin/tempo-em-familia-status
	install -Dm755 bin/tempo-em-familia-daemon     $(DESTDIR)$(PREFIX)/sbin/tempo-em-familia-daemon
	install -Dm755 bin/tempo-em-familia-pam-check  $(DESTDIR)$(PREFIX)/libexec/$(PKG)/pam-check
	install -Dm644 data/$(PKG).service             $(DESTDIR)$(PREFIX)/lib/systemd/system/$(PKG).service
	install -Dm644 data/pam-config                 $(DATADIR)/pam-configs/$(PKG)
	install -Dm644 data/$(APPID).desktop           $(DATADIR)/applications/$(APPID).desktop
	install -Dm644 data/$(PKG)-status.desktop      $(DATADIR)/applications/$(PKG)-status.desktop
	install -Dm644 data/$(APPID).metainfo.xml      $(DATADIR)/metainfo/$(APPID).metainfo.xml
	install -Dm644 data/$(PKG).svg                 $(DATADIR)/icons/hicolor/scalable/apps/$(PKG).svg
	install -d $(DATADIR)/man/man1 $(DATADIR)/man/man8
	gzip -9n -c man/tempo-em-familia.1          > $(DATADIR)/man/man1/tempo-em-familia.1.gz
	gzip -9n -c man/tempo-em-familia-status.1   > $(DATADIR)/man/man1/tempo-em-familia-status.1.gz
	gzip -9n -c man/tempo-em-familia-daemon.8   > $(DATADIR)/man/man8/tempo-em-familia-daemon.8.gz
	chmod 644 $(DATADIR)/man/man1/*.gz $(DATADIR)/man/man8/*.gz

test:
	python3 -m unittest discover -s tests -v

validate:
	appstreamcli validate --no-net data/$(APPID).metainfo.xml
	desktop-file-validate data/*.desktop

# Pacote .deb sem precisar de debhelper (só dpkg-deb). O PPA usa a pasta debian/.
deb:
	rm -rf $(BUILD)
	$(MAKE) --no-print-directory install DESTDIR=$(CURDIR)/$(BUILD)
	install -d $(BUILD)/DEBIAN $(BUILD)/usr/share/doc/$(PKG)
	install -m644 debian/copyright $(BUILD)/usr/share/doc/$(PKG)/copyright
	gzip -9n -c debian/changelog > $(BUILD)/usr/share/doc/$(PKG)/changelog.gz
	python3 packaging/mkcontrol.py debian/control $(VERSION) $(BUILD) > $(BUILD)/DEBIAN/control
	for s in postinst prerm postrm; do \
	  sed '/#DEBHELPER#/d' debian/$(PKG).$$s > $(BUILD)/DEBIAN/$$s; chmod 755 $(BUILD)/DEBIAN/$$s; done
	chmod 644 $(BUILD)/usr/share/doc/$(PKG)/changelog.gz
	find $(BUILD) -type d -exec chmod 755 {} +
	cd $(BUILD) && find usr -type f -exec md5sum {} + > DEBIAN/md5sums
	install -d dist
	dpkg-deb --root-owner-group -Zxz --build $(BUILD) $(DEB)
	@echo "Pacote gerado: $(DEB)"

clean:
	rm -rf build dist
	find . -name __pycache__ -prune -exec rm -rf {} +
