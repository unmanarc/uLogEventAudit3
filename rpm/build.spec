%define name uLogEventAudit3
%define version 3.0.0
%define build_timestamp %{lua: print(os.date("%Y%m%d"))}
Name:           %{name}
Version:        %{version}
Release:        %{build_timestamp}.git%{?dist}
Summary:        Unmanarc's Log and Event Audit Platform
License:        SSPL-1.0 OR LicenseRef-Commercial
URL:            https://github.com/unmanarc/uAuditAnalyzer3
Source0:        https://github.com/unmanarc/uAuditAnalyzer3/archive/master.tar.gz#/%{name}-%{version}-%{build_timestamp}.tar.gz
Group:          Applications/Internet
%define cmake cmake
%if 0%{?rhel} == 6
%define cmake cmake3
%endif
%if 0%{?rhel} == 7
%define cmake cmake3
%endif
%if 0%{?rhel} == 8
%define debug_package %{nil}
%endif
%if 0%{?rhel} == 9
%define debug_package %{nil}
%endif
%if 0%{?fedora} >= 33
%define debug_package %{nil}
%endif
BuildRequires: libMantids30-devel >= 3.0.0
BuildRequires: uFastAuthD3-apisync-devel >= 3.0.0
BuildRequires: %{cmake} systemd zlib-devel boost-devel gcc-c++ sqlite-devel
%if 0%{?rhel} == 7
BuildRequires:  openssl11-devel
%else
BuildRequires:  openssl-devel
%endif
Requires: libMantids30 >= 3.0.0
Requires: uFastAuthD3-apisync >= 3.0.0
Requires: zlib boost-regex boost-system boost-json sqlite
%if 0%{?rhel} == 7
Requires:       openssl11
%else
Requires:       openssl
%endif
%description
This package contains uLogEventAudit3 is intended to be a highly-efficient application for processing auditd logs received via rsyslog. It is being actively used in many enterprise-level environments for detecting potential threats and providing instant alerts using messaging applications, bots or other means.
%prep
%autosetup -n uAuditAnalyzer3-master
%build
%if 0%{?rhel} == 7
%{cmake} -DCMAKE_VERBOSE_MAKEFILE:BOOL=ON -DCMAKE_INSTALL_PREFIX:PATH=/usr -DCMAKE_BUILD_TYPE=MinSizeRel -DSSLRHEL7=ON
%else
%{cmake} -DCMAKE_VERBOSE_MAKEFILE:BOOL=ON -DCMAKE_INSTALL_PREFIX:PATH=/usr -DCMAKE_BUILD_TYPE=MinSizeRel
%endif
make %{?_smp_mflags}
%clean
rm -rf $RPM_BUILD_ROOT
%install
rm -rf $RPM_BUILD_ROOT
%if 0%{?fedora} >= 33
ln -s . %{_host}
%endif
%if 0%{?rhel} >= 9
ln -s . %{_host}
ln -s . redhat-linux-build
%endif
%if 0%{?fedora} == 35
ln -s . redhat-linux-build
%endif
%if "%{_host}" == "powerpc64le-redhat-linux-gnu"
ln -s . ppc64le-redhat-linux-gnu
%endif
%if "%{_host}" == "s390x-ibm-linux-gnu"
ln -s . s390x-redhat-linux-gnu
%endif
%if "%{cmake}" == "cmake3"
%cmake3_install
%else
%cmake_install
%endif
mkdir -vp $RPM_BUILD_ROOT/var/www
cp -a ul3_web/var/www/ulogeventaudit3 $RPM_BUILD_ROOT/var/www
mkdir -vp $RPM_BUILD_ROOT/etc/ulogeventaudit3
cp -a etc/ulogeventaudit3/. $RPM_BUILD_ROOT/etc/ulogeventaudit3/
find $RPM_BUILD_ROOT/etc/ulogeventaudit3 -type f -exec chmod 600 {} +
mkdir -vp $RPM_BUILD_ROOT/usr/lib/systemd/system
cp etc/systemd/system/*.service $RPM_BUILD_ROOT/usr/lib/systemd/system/
chmod 644 $RPM_BUILD_ROOT/usr/lib/systemd/system/*.service
%files
%license LICENSE
%doc README.md BUILD.md CONFIGURATION.md
%{_bindir}/ul3_alert
%{_bindir}/ul3_log2json
%{_bindir}/ul3_web
%dir /etc/ulogeventaudit3
%config(noreplace) /etc/ulogeventaudit3/*
/var/www/ulogeventaudit3/*
/usr/lib/systemd/system/ul3_alert.service
/usr/lib/systemd/system/ul3_web.service
/usr/lib/systemd/system/ul3_log2json.service
%post
# Disable development debug logging only on initial installation; preserve it on upgrades.
if [ "$1" -eq 1 ]; then
    sed -i -E 's/^([[:space:]]*Debug[[:space:]]+)true([[:space:]]*)$/\1false\2/' \
        /etc/ulogeventaudit3/services/*.conf
fi
%systemd_post ul3_alert.service
%systemd_post ul3_web.service
%systemd_post ul3_log2json.service
%preun
%systemd_preun ul3_alert.service
%systemd_preun ul3_web.service
%systemd_preun ul3_log2json.service
%postun
%systemd_postun_with_restart ul3_alert.service
%systemd_postun_with_restart ul3_web.service
%systemd_postun_with_restart ul3_log2json.service
%changelog
