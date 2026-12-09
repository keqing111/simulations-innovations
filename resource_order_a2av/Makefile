PYTHON ?= python3
CXX ?= g++
CXXFLAGS := -O2 -std=c++17 -fno-fast-math -ffp-contract=off
.PHONY: native test
native: build/dependency_partial.so build/dependency_prefix.so
build:
	mkdir -p build
build/dependency_partial.so: resource_order/dependency_native.cpp | build
	$(CXX) $(CXXFLAGS) -fPIC -shared $< -o $@
build/dependency_prefix.so: resource_order/dependency_prefix.cpp | build
	$(CXX) $(CXXFLAGS) -fPIC -shared $< -o $@
test: native
	$(PYTHON) tools/test_portable.py
