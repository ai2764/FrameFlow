# FrameFlow Linux x86_64

For the current private runtime see [Tela 0.6.4](../README.md#tela-064-private-update). The original build instructions follow.

Review [distribution requirements](../../THIRD_PARTY.md) before sharing any build. The build uses a private, clean workspace outside the repository. Keep the
patched Tela source at src, including its local motion-context changes on
694a37177a438eb73c9f37e80482044a69e4a517. The unmodified upstream checkout
lacks the patch. Copy src/native to native in the workspace. Extract the
verified NVIDIA CUDA 12.8.1 Linux redistributables for cuda_nvcc, cuda_cudart,
cuda_cccl, cuda_nvrtc and libcublas into cuda with the archive prefix removed.
Use GCC 13, CMake 3.31, Ninja, uv and Python 3.10+ on Ubuntu 22.04.

Run from the workspace. Set REPO to the FrameFlow source directory.
Use an empty runtime folder for the pinned Python dependencies.

~~~sh
export PATH="$PWD/cuda/bin:$PATH"
export UV_PYTHON_INSTALL_DIR="$PWD/py"
uv python install 3.12.16 --no-bin
uv pip install --only-binary=:all: --target runtime \
    --python "$PWD/py/cpython-3.12.16-linux-x86_64-gnu/bin/python3.12" \
    -r "$REPO/packaging/linux/runtime.txt"
cmake -S native -B bnative -G Ninja -DCMAKE_BUILD_TYPE=Release -DH3_TESTS=OFF \
    -DCMAKE_CXX_COMPILER="$(command -v g++-13)" \
    -DCMAKE_CUDA_HOST_COMPILER="$(command -v g++-13)" \
    -DCMAKE_CUDA_ARCHITECTURES='86-real;89-real;120' \
    -DCMAKE_EXE_LINKER_FLAGS="-static-libstdc++ -static-libgcc" \
    -DCMAKE_SKIP_RPATH=ON -DCUDAToolkit_ROOT="$PWD/cuda"
cmake --build bnative --target h3-cli --parallel 8
python3 -B "$REPO/packaging/linux/bundle.py" . release/FrameFlow-Linux-x86_64.run
cp "$REPO/packaging/linux/install.yml" release/
cd release
sha256sum FrameFlow-Linux-x86_64.run install.yml > SHA256SUMS
ansible-playbook -i localhost, install.yml -e frameflow_prefix="$PWD/test-install"
~~~

Repeat the playbook to check idempotence. Run test-install/frameflow with
--no-browser on an unused port. Use the model paths listed in Installation.txt
for a separate GPU test. The playbook uses localhost and never downloads weights.
