"""Neutral multi-module Java + MyBatis fixture builder (WP-01 / §9 E2E).

Builds a REAL, neutral (no RuoYi / business-repo dependency) Maven multi-module
project with Java sources, Mapper XML, SQL table access, test assets, project +
governance config and a git history. Used by the artifact-contract test and the
four end-to-end fixtures so the main chain runs against real production scripts,
never an empty registry or a mocked artifact path.

Default = a CLEAN project (allowed dependencies only, own-table mapper access) so
the core-four scan COMPLETED and the gate can PASS. ``debt=True`` introduces a
stable cross-module violation for the historical-debt fixture.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

POM_PARENT = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>demo-parent</artifactId>
  <version>1.0.0</version>
  <packaging>pom</packaging>
  <modules>
    <module>common</module>
    <module>core</module>
    <module>biz</module>
  </modules>
</project>
"""

POM_JAR = """<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <artifactId>{artifact}</artifactId>
  <packaging>jar</packaging>
</project>
"""

CONFIG_TMPL = """schema_version: 1
project:
  project_id: {pid}
  project_name: {pid}
  root: ".."
technology:
  java:
    enabled: true
    build_tool: maven
  mybatis:
    enabled: true
modules:
  - module_id: common
    module_path: "common"
    kind: java
    source_roots: ["src/main/java"]
    test_roots: ["src/test/resources"]
    package_prefix: com.example.common
    owned_tables: [app_common]
    allowed_dependencies: []
  - module_id: core
    module_path: "core"
    kind: java
    source_roots: ["src/main/java"]
    test_roots: ["src/test/java", "src/test/resources"]
    mapper_roots: ["src/main/resources/mapper"]
    package_prefix: com.example.core
    owned_tables: [app_core]
    allowed_dependencies: [common]
    public_services: [ICoreService]
  - module_id: biz
    module_path: "biz"
    kind: java
    source_roots: ["src/main/java"]
    test_roots: ["src/test/resources"]
    mapper_roots: ["src/main/resources/mapper"]
    package_prefix: com.example.biz
    owned_tables: [app_biz]
    allowed_dependencies: [core, common]
build:
  commands:
    - id: build
      argv: ["mvn", "-B", "package"]
      working_dir: "."
governance:
  mode: observe
  applicable_profiles: [java-spring]
"""

JAVA = {
    "common/src/main/java/com/example/common/CommonHelper.java":
        "package com.example.common;\n\npublic class CommonHelper {\n"
        "    public String help() { return \"ok\"; }\n}\n",
    "core/src/main/java/com/example/core/ICoreService.java":
        "package com.example.core;\n\npublic interface ICoreService {\n"
        "    String describe();\n}\n",
    "core/src/main/java/com/example/core/CoreMapper.java":
        "package com.example.core;\n\npublic interface CoreMapper {\n"
        "    String selectById(Long id);\n}\n",
    "core/src/main/java/com/example/core/CoreServiceImpl.java":
        "package com.example.core;\n\n"
        "import com.example.common.CommonHelper;\n"
        "import org.springframework.beans.factory.annotation.Autowired;\n\n"
        "public class CoreServiceImpl implements ICoreService {\n"
        "    @Autowired\n"
        "    private CommonHelper commonHelper;\n\n"
        "    public String describe() { return commonHelper.help(); }\n"
        "}\n",
    "biz/src/main/java/com/example/biz/IBizService.java":
        "package com.example.biz;\n\npublic interface IBizService {\n"
        "    String name();\n}\n",
    "biz/src/main/java/com/example/biz/BizMapper.java":
        "package com.example.biz;\n\npublic interface BizMapper {\n"
        "    String selectName(Long id);\n}\n",
    "biz/src/main/java/com/example/biz/BizServiceImpl.java":
        "package com.example.biz;\n\n"
        "import com.example.core.ICoreService;\n"
        "import com.example.common.CommonHelper;\n"
        "import javax.annotation.Resource;\n\n"
        "public class BizServiceImpl implements IBizService {\n"
        "    private final ICoreService coreService;\n\n"
        "    @Resource\n"
        "    private CommonHelper commonHelper;\n\n"
        "    public BizServiceImpl(ICoreService coreService) {\n"
        "        this.coreService = coreService;\n"
        "    }\n\n"
        "    public String name() { return coreService.describe(); }\n"
        "}\n",
}

MAPPER_CLEAN = {
    "core/src/main/resources/mapper/CoreMapper.xml":
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<mapper namespace="com.example.core.CoreMapper">\n'
        '    <select id="selectById" resultType="string">\n'
        '        SELECT name FROM app_core WHERE id = #{id}\n'
        '    </select>\n'
        '</mapper>\n',
    "biz/src/main/resources/mapper/BizMapper.xml":
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<mapper namespace="com.example.biz.BizMapper">\n'
        '    <select id="selectName" resultType="string">\n'
        '        SELECT name FROM app_biz WHERE id = #{id}\n'
        '    </select>\n'
        '</mapper>\n',
}

# A stable cross-module violation: core's mapper writes biz-owned app_biz.
MAPPER_DEBT_EXTRA = {
    "core/src/main/resources/mapper/CoreCrossMapper.xml":
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<mapper namespace="com.example.core.CoreCrossMapper">\n'
        '    <insert id="insertBiz">\n'
        '        INSERT INTO app_biz (name) VALUES (#{name})\n'
        '    </insert>\n'
        '</mapper>\n',
}

SQL_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS app_common (id BIGINT PRIMARY KEY, name VARCHAR(64));\n"
    "CREATE TABLE IF NOT EXISTS app_core (id BIGINT PRIMARY KEY, name VARCHAR(64));\n"
    "CREATE TABLE IF NOT EXISTS app_biz (id BIGINT PRIMARY KEY, name VARCHAR(64));\n"
)

TEST_JAVA = {
    "core/src/test/java/com/example/core/CoreServiceTest.java":
        "package com.example.core;\n\npublic class CoreServiceTest {\n"
        "    public void testDescribe() { assert new CoreServiceImpl() != null; }\n"
        "}\n",
}
TEST_SQL = {
    "core/src/test/resources/fixtures/core-fixture.sql":
        "INSERT IGNORE INTO app_core (id, name) VALUES (1, 'seed');\n",
    "biz/src/test/resources/fixtures/biz-fixture.sql":
        "INSERT IGNORE INTO app_biz (id, name) VALUES (1, 'seed');\n",
    "common/src/test/resources/fixtures/common-fixture.sql":
        "INSERT IGNORE INTO app_common (id, name) VALUES (1, 'seed');\n",
}


def _write(root: Path, rel: str, content: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def build_java_project(root: Path, project_id: str = "javaproj",
                       debt: bool = False, git: bool = True) -> Path:
    """Materialize a neutral multi-module Java + MyBatis project under root.

    Returns the config path (.aegis/aegis-project.yaml)."""
    root = Path(root)
    (root / ".aegis").mkdir(parents=True, exist_ok=True)
    config = root / ".aegis" / "aegis-project.yaml"
    config.write_text(CONFIG_TMPL.format(pid=project_id), encoding="utf-8")
    _write(root, "pom.xml", POM_PARENT)
    for mod in ("common", "core", "biz"):
        _write(root, f"{mod}/pom.xml", POM_JAR.format(artifact=f"demo-{mod}"))
    for rel, content in JAVA.items():
        _write(root, rel, content)
    for rel, content in MAPPER_CLEAN.items():
        _write(root, rel, content)
    if debt:
        for rel, content in MAPPER_DEBT_EXTRA.items():
            _write(root, rel, content)
    _write(root, "sql/schema.sql", SQL_SCHEMA)
    for rel, content in TEST_JAVA.items():
        _write(root, rel, content)
    for rel, content in TEST_SQL.items():
        _write(root, rel, content)
    if git:
        git_init_commit(root)
    return config


def git_init_commit(root: Path, message: str = "init") -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "init", "-q"], cwd=root, env=env, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, env=env, capture_output=True)
    subprocess.run(["git", "commit", "-qm", message], cwd=root, env=env,
                   capture_output=True)
