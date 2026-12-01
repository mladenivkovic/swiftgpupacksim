Note: This readme is probably best read in a markdown reader or
[on github](https://github.com/mladenivkovic/swiftgpupacksim/blob/main/sim/README.md)
rather than in plain text.




swiftgpupacksim
===============

Runs the actual simulation of packing/unpacking.


Building the program
--------------------

1) Run `./autoreconf --install --symlink --force` or simply `./autogen.sh`

2) Run `./configure`.
   The interesting options are: (Explanations below)

  ```
  --enable-no-cuda-mallochost
                          Disable cudaMallocHost calls and use malloc instead
                          [yes/no]
  --enable-vectorization-pragmas
                          Enable manually encouraged vectorization through
                          simd pragmas (default: no) [yes/no]
  --enable-packed-structs add __attribute__((packed)) to structs (default: no)
                          [yes/no]
  --with-particle-memory-layout=<method>
                          Particle memory layout to use [aos, soa, upstream,
                          pack-gradient, pack-force, pack-shared, default: aos]
  --with-particle-access=<value>
                          Particle data access variant to use [part-struct,
                          global-var, explicit-var, default: part-struct]
  --with-loop-split=<value>
                          Loop splitting variant to use [none, by-struct,
                          by-element, by-type, by-struct-and-type. Default: none]
  --with-struct-align=<value>
                          SWIFT_STRUCT_ALIGNMENT to use [-1, 1, 2, 4, 8, 16,
                          32, 64 default: -1 (=manual (hardcoded) struct
                          align)]
  --with-part-align=<value>
                          SWIFT_PART_ALIGNMENT to use (memalign arrays of
                          particle data) [-1, 1, 32, 64, 128, 256, default: -1
                          (=same as SWIFT_STRUCT_ALIGNMENT)]
  --with-cache-flush=<value>
                          Cache flushing method between each pack/unpack
                          operation. [array, bigarray, x86. Default: array]
  --with-cache-line-size=<value>
                          SWIFT_STRUCT_ALIGNMENT to use for x86 flushing
                          method. [default: 64]
  --enable-parallel-init  Enable parallel particle initialisation [no/yes]
  --with-buffer-layout=<value>
                          Memory layout of the host-side GPU transfer
                          (send/recv) buffers [aos, soa. Default: aos]. soa
                          requires --with-particle-access=global-var
  ```





  Interesting developer options:


  ```
  --enable-debug          Enable debugging symbols

  --enable-debugging-checks
                          Enable additional debugging checks

  --enable-sanitizer      Enable memory error detection using address
                          sanitizer [no/yes]

  --enable-undefined-sanitizer
                          Enable detection of code that causes undefined
                          behaviour [no/yes]

  --enable-compiler-warnings
                          Enable compile time warning flags, if compiler is
                          known [error/no/yes)]

  --enable-optreport      Enable optimization reports, if compiler is known
                          [error/no/yes)]

  --enable-buffer-dump    Correctness check: replay serially with
                          deterministic data and dump GPU buffer contents after
                          each pack/unpack, plus the final particle state, to
                          gpu_buffer_dump.bin. Timings are meaningless.
                          [no/yes]
  ```



Build variants explanation
--------------------------

- `--with-particle-memory-layout=<method>`
  Particle memory layout to use:
  - `aos`: Array of Structs. One big particle struct in a single global array.
  - `upstream`: Same as `aos`, but the struct fields are arranged the same way
    SWIFT/upstream SPHENIX particle is arranged, whereas `aos` follows the same
    order as the fields are used in the packing and unpacking operations.
  - `soa`: Struct of Arrays. Each particle data field is stored in its own
    array.
  - `pack-gradient`: Particle data is split into several structs. Structs
    correspond to the data fields needed for packing operations (unpacking is
    disadvantaged). Fields needed in both force and gradient packs/unpacks are
    stored in the `gradient` struct.
  - `pack-force`: Same as `pack-gradient`, but fields needed in both force and
    gradient packs/unpacks are stored in the `force` struct.
  - `pack-shared`: Same as `pack-gradient`, but fields needed in both force and
    gradient packs/unpacks are stored in a separate `shared` struct.

- `--with-particle-access=<value>`
  Select particle data access variant, i.e. which getter/setter to use (or: how
  the getter/setters work). Could be passing a `struct part* p` to the getter
  (`part-struct`), could be passing a pointer to the particle data arrays + an
  integer index of where the particle is located in that array (`explicit-var`),
  could be passing just an integer index of a particle and using a globally
  defined variable which is in global scope (`global-var`).

- `--with-loop-split=<value>`
  Manually split the data copying loop into several loops. Either do:
  - a single loop accessing all of a single particle's data (`none`), or
  - make a new loop for each particle data struct on CPU (`by-struct`), or
  - make a new loop for each element of the particle data being accessed
    (`by-element`) (This is essentially SoA access), or
  - make a new loop for each data type (`by-type`), or
  - make a new loop wfor each particle data struct and split those loops
    further by struct field/member data type (`by-struct-and-type`).

- `--with-cache-flush=<value>`
  Varying methods of flushing the cache between each packing/unpacking
  operation.
  - `array`: Use a garbage array (~2MB) to read and write junk data from.
  - `bigarray`: Same as `array`, but use ~10MB junk array.
  - `x86`: Use actual x86 intrinsics and evacuate entire particle data array
    from caches. Naturally, this only works on x86 architectures. IMPORTANT:
    also check the `--with-cache-line-size` option below.

- `--with-cache-line-size=<value>`
  When running with `--with-cache-flush=x86`, the correct cache line size of the
  hardware used needs to be specified. Default is 64. Check your system using
  e.g. *     `getconf -a | grep CACHE `

- `--enable-parallel-init`
  Enable parallel particle initialisation. Main purpose of this is to fiddle
  with the First Touch Principle: This should ensure/encourage particle data to
  be more evenly distributed in memory closer to the cores the threads are
  running on by initialising (first-touching) the particle data in parallel.

- `--with-buffer-layout=<value>`
  Memory layout of the host-side GPU transfer buffers that the particles are
  packed into and unpacked from:
  - `aos`: Array of Structs (default). The send/recv structs of
    `src/swift_placeholders/cuda/gpu_part_structs.h`, as in SWIFT.
  - `soa`: Struct of Arrays. One array per scalar quantity (e.g. `x`, `y`, `z`
    and `h` in separate arrays instead of one `float4`). Only implemented for
    `--with-particle-access=global-var`. The start of array `f` of a buffer is
    shifted by `f * GPU_BUFFER_SOA_STAGGER` (default 64) bytes, so that the
    arrays do not all map to the same L1 cache sets.

  The global-var pack/unpack functions access the buffers only through the
  getters/setters in `src/swift_placeholders/cuda/gpu_part_buffer_access.h`.
  That file is generated by `generate_gpu_part_buffer_access.py` in the same
  directory; if `gpu_part_structs.h` changes, update the tables at the top of
  the script and rerun it. For `aos`, the accessors are macros that expand to
  the original member accesses, so the code compiled for `aos` buffers is the
  same as without the accessors.

- `--enable-buffer-dump`
  Correctness check for the buffer layouts. Particles get deterministic,
  particle-dependent values, all events are replayed serially on one thread,
  the recv buffers are filled with deterministic values before each unpack, and
  the buffer contents after every pack and unpack and the final particle state
  are written to `gpu_buffer_dump.bin`, field by field in a fixed order that
  does not depend on the buffer layout. Dumps of builds that differ only in
  buffer layout must therefore be bitwise identical. All particles are active
  in this mode. Timings are meaningless.




Buffer layout scripts
---------------------

- `make_buffer_layout_variants.sh <node> <outdir> [options]`: build all
  global-var executables for the buffer layout comparison (buffer layout x
  loop split x particle layout), named
  `swiftgpupack_<node>_<layout>_global-var_<split>_<buffer>`. Each executable
  gets a `.build` file with the commit and configure flags it was built with.
  Used by `examples/job_buffer_layouts_*.slm`.
- `check_buffer_layouts.sh [options]`: for every particle layout and loop
  split (global-var), build with `--enable-buffer-dump` for both buffer
  layouts, run on a small test log and check that the dumps are bitwise
  identical. Summary in `<workdir>/summary.txt`.
- `dump_all_configs.sh -o <outdir> [-r <reference outdir>] [options]`: build and
  run `--enable-buffer-dump` binaries for all particle access types, loop
  splits and particle layouts (AoS buffers, plus SoA buffers for global-var),
  in parallel, and keep the dumps. With `-r`, compare every dump with the one
  of an earlier call, e.g. to check that a code change leaves all packed and
  unpacked values unchanged.
- `check_buffer_field_writes.py`: static check that, for every particle layout
  and loop split, the global-var pack functions write the same buffer fields
  (and the unpack functions read the same ones) as the `none` split, each
  exactly once.

Usage and options of each script are described in the comment at its top.
The test logs in `../data/` are stored with Git LFS (`git lfs pull`).

