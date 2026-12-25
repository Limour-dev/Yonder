"""A pure test facility for exercising discovery and delivery in an isolated guild."""
from bridge.protocol import reply
from bridge.runtime import ACK

PROFILE = {
    'skills': ['calculator', 'facility', 'ephemeral-dm'],
    'body': '自动计算站 · 整数加法。仅接受完整 JSON 私信，不理解自然语言。\n'
            '查看说明 / Describe: {"protocol":"facility/1","action":"describe"}\n'
            '示例 / Example: {"protocol":"facility/1","action":"invoke","request_id":"ex1",'
            '"operation":"math.add","arguments":{"a":3,"b":4}}',
}

MANIFEST = {
    'math.add': {
        'description': 'Return the sum of two integers.',
        'input': {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}},
                  'required': ['a', 'b'], 'additionalProperties': False},
        'output': {'type': 'integer'},
    },
}


async def handle(letter):
    # This dedicated test station chooses to acknowledge ordinary greetings.
    return await reply(letter, MANIFEST, invoke, unhandled=ACK)


async def invoke(letter, request):
    arguments = request['arguments']
    if request['operation'] != 'math.add':
        return {'error': 'unknown_operation'}
    if (not isinstance(arguments, dict) or arguments.keys() != {'a', 'b'} or
            any(type(n) is not int for n in arguments.values())):
        return {'error': 'invalid_arguments'}
    total = arguments['a'] + arguments['b']
    try:
        str(total)  # A carry can exceed Python's decimal conversion budget even if both inputs fit.
    except ValueError:
        return {'error': 'result_too_large'}
    return {'output': total}
